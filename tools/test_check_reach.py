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


def fixture_command(script):
    # A test supplies a separate baseline just as the real parent supplies --standards.
    folder = script.parent
    library = folder / "templates/review/lib"
    if not library.exists():
        library.mkdir(parents=True)
        for source in folder.glob("*.sh"):
            (library / source.name).write_bytes(source.read_bytes())
    return [sys.executable, str(script), "--standards", str(folder)]


def operation_fixture(folder):
    for name in ("land.sh", "autotests.sh", "review.sh", "pr-post.sh", "publish.sh"):
        script = Path(folder, name)
        script.write_text("#!/bin/sh\nexit 0\n")
        script.chmod(0o700)
    return f"""from pathlib import Path
lib = Path({str(folder)!r})
def step(name):
    return subprocess.run([str(lib / name)]).returncode, ""
def verify_work():
    step("autotests.sh")
    step("review.sh")
    (lib / "qa.json").write_text("{{}}")
    (lib / "report.md").write_text("done")
    return step("pr-post.sh")
world.land = lambda: step("land.sh")
world.merge = lambda: step("publish.sh")
world.check_work = verify_work
"""


class SiblingResults(unittest.TestCase):
    def test_ignored_subdirectory_cannot_hide_a_link_in_probe_tools(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            base, candidate = root / "base", root / "candidate"
            for tools in (base, candidate / "tools"):
                (tools / "__pycache__").mkdir(parents=True)
            self.assertTrue(ways["trusted_probe_tools"](base, candidate))
            (candidate / "tools/__pycache__/linked.py").symlink_to(base)
            self.assertFalse(ways["trusted_probe_tools"](base, candidate))

    def test_base_claim_tracks_parent_until_publication_or_exit(self):
        import fcntl
        busy = ways["check_workers"]()["sibling_busy"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cache = root / "cache"
            a, b = [root / (letter * 64 + ".partial") for letter in "ab"]
            with a.with_suffix(".lock").open("a") as first, b.with_suffix(".lock").open("a") as second:
                for owner in first, second:
                    fcntl.flock(owner, fcntl.LOCK_EX)
                self.assertFalse(busy(cache, "batch", a / "inputs"))
                self.assertFalse(busy(cache, "batch", a / "retry"))
                self.assertTrue(busy(cache, "batch", b / "inputs"))
                self.assertFalse(busy(cache, "other", b / "inputs"))
                fcntl.flock(first, fcntl.LOCK_UN)
                self.assertFalse(busy(cache, "batch", b / "inputs"))
                self.assertFalse(ways["verified_faults"](cache, "batch"))
                self.assertTrue((cache / "batch.owner").samefile(second.name))

    def test_busy_base_does_not_hold_up_candidate_or_wait_after_publication(self):
        run = ways["check_workers"]()["run_during_base_check"]
        for published, expected in ((True, ["claim", "candidate", "result"]),
                                    (False, ["claim", "candidate", "result", "claim"])):
            calls = []
            def busy(*args):
                calls.append("claim")
                return len(calls) == 1
            def ready():
                calls.append("result")
                return published
            with patch.dict(run.__globals__, sibling_busy=busy):
                self.assertTrue(run(None, None, None, lambda: calls.append("candidate"), ready))
            self.assertEqual(calls, expected)

    def test_slow_publisher_does_not_block_indefinitely(self):
        from unittest.mock import Mock
        run = ways["check_workers"]()["run_during_base_check"]
        clock = Mock()
        clock.monotonic.side_effect = [0, 3, 5, 6]
        candidate = Mock()
        with patch.dict(run.__globals__, sibling_busy=lambda *_: True, time=clock):
            self.assertTrue(run(None, None, None, candidate, lambda: False))
        candidate.assert_called_once_with()
        clock.sleep.assert_called_once()

    def test_worker_error_keeps_other_results_and_retry_hints(self):
        import concurrent.futures
        import io
        errors = {"first": RuntimeError("first fault"), "second": ValueError("second fault")}

        def run(name):
            if name in errors:
                raise errors[name]
            return name == "miss"

        names = ["first", "second", "miss", "ok"]
        with tempfile.TemporaryDirectory() as tmp, concurrent.futures.ThreadPoolExecutor(1) as pool:
            folder = Path(tmp)
            ways["retry_hint"](folder, "probe", "second", True)
            observed = {}
            with patch("sys.stdout", io.StringIO()) as output, self.assertRaises(RuntimeError) as caught:
                for name, result in ways["completed"](pool, names, run, folder, "probe"):
                    observed[name] = result
            self.assertIs(caught.exception, errors["first"])
            self.assertEqual(observed, {"ok": False, "miss": True})
            for name in errors:
                self.assertIn(str(errors[name]), output.getvalue())
            self.assertEqual([n for n in names if ways["retry_hint"](folder, "probe", n)],
                             ["first", "second", "miss"])


    def test_worker_error_does_not_discard_ordinary_failure_reason(self):
        import io
        from contextlib import nullcontext
        def run(standards, folder, name):
            if name == "first":
                raise RuntimeError("lost worker")
            return [(name, "missing prerequisite", ["only in full output"])]

        workers = {"capacity": lambda: 1, "worker": nullcontext}
        with patch.dict(ways["try_all"].__globals__, WAYS={"first": None, "last": None},
                        try_way=run, check_workers=lambda: workers), patch("sys.stdout", io.StringIO()) as out:
            with self.assertRaisesRegex(RuntimeError, "lost worker"):
                ways["try_all"]("fixture", ["first", "last"])
        self.assertIn("missing prerequisite", out.getvalue())
        self.assertNotIn("only in full output", out.getvalue())


    def test_worker_interrupt_preserves_later_sibling_results(self):
        import concurrent.futures
        def run(name):
            if name == "early":
                raise KeyboardInterrupt("worker interrupted")
            return "sibling failure"

        with concurrent.futures.ThreadPoolExecutor(1) as pool:
            observed = []
            with self.assertRaisesRegex(KeyboardInterrupt, "worker interrupted"):
                for item in ways["completed"](pool, ["early", "last"], run, None, "probe"):
                    observed.append(item)
        self.assertEqual(observed, [("last", "sibling failure")])

    def test_collector_interrupt_does_not_consume_the_next_result(self):
        import concurrent.futures
        from unittest.mock import Mock
        order = []
        def futures(pending):
            for future in pending:
                order.append(pending[future])
                yield future
        pool = Mock()
        pool.submit.side_effect = lambda *args: Mock(result=Mock(side_effect=KeyboardInterrupt),
                                                     exception=Mock(return_value=None))
        with patch.object(concurrent.futures, "as_completed", futures), self.assertRaises(KeyboardInterrupt):
            list(ways["completed"](pool, ["early", "last"], None, None, "probe"))
        self.assertEqual(order, ["early"])

    def test_interruption_reports_already_collected_failures(self):
        import io
        def interrupted(*args):
            yield "first", [("first", "earlier reason", [])]
            raise KeyboardInterrupt
        with patch.dict(ways["try_all"].__globals__, completed=interrupted, WAYS={"first": None, "second": None}), \
                patch("sys.stdout", io.StringIO()) as out, self.assertRaises(KeyboardInterrupt):
            ways["try_all"]("fixture", ["first", "second"])
        self.assertIn("earlier reason", out.getvalue())

    def test_worker_exit_cannot_hide_a_missed_check_or_end_the_gate_successfully(self):
        import concurrent.futures
        def run(name):
            if name == "early":
                raise SystemExit(0)
            return True

        with tempfile.TemporaryDirectory() as tmp, concurrent.futures.ThreadPoolExecutor(1) as pool:
            folder = Path(tmp)
            observed = []
            with self.assertRaisesRegex(RuntimeError, "early"):
                for name, result in ways["completed"](pool, ["early", "miss"], run, folder, "probe"):
                    observed.append((name, result))
            self.assertEqual(observed, [("miss", True)])
            for name in ("early", "miss"):
                self.assertTrue(ways["retry_hint"](folder, "probe", name))

    def test_retry_environment_never_selects_the_primary_error(self):
        from contextlib import nullcontext
        def run(standards, folder, name):
            raise RuntimeError(name)

        workers = {"capacity": lambda: 1, "worker": nullcontext}
        with patch.dict(ways["try_all"].__globals__, WAYS={"first": None, "last": None},
                        try_way=run, check_workers=lambda: workers), patch.dict(
                            os.environ, STANDARDS_RETRY_FIRST="last"):
            with self.assertRaisesRegex(RuntimeError, "^first$"):
                ways["try_all"]("fixture", ["first", "last"])

    def test_cached_success_survives_closed_progress_stream(self):
        import io
        closed = io.StringIO()
        closed.close()
        with tempfile.TemporaryDirectory() as tmp:
            ways["checked"](tmp, "probe", "done", lambda: [], [])
            with patch("sys.stdout", closed), patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(ways["checked"](tmp, "probe", "done", self.fail, []), [])
            self.assertIn("Resuming", err.getvalue())
            with patch("sys.stdout", None), patch("sys.stderr", io.StringIO()) as err:
                self.assertEqual(ways["checked"](tmp, "probe", "done", self.fail, []), [])
            self.assertIn("Resuming", err.getvalue())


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

    def test_file_setup_is_required_before_a_scenario(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "skip.py")
            script.write_text("""class Broken(Exception): pass
def halved(): pass
def skipped(world): raise AssertionError("ran without setup")
WAYS = {"the base moves": skipped}
def main(): WAYS["the base moves"](object())
main()
""")
            result = subprocess.run([sys.executable, "-B", str(CHECK.with_name("observe_checks.py")),
                                     str(Path(tmp, "receipt")), str(script)],
                                    capture_output=True, text=True, timeout=30)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("the base moves: file preparation missing", result.stderr)

    def test_class_can_hide_a_checker_source_alias(self):
        old = """from pathlib import Path
location = __file__
class Inputs:
    path = location
def no_review(world): assert Path(Inputs.path).read_text()
def failed_qa(world): pass
WAYS = {"first": no_review, "second": failed_qa}
"""
        new = old.replace("pass", "print(1)")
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
                    (required, "items", True, 1), (required, "items", False, 1),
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
        import ast
        import inspect
        preserves = runpy.run_path(str(CHECK.with_name("observe_checks.py")))["preserves_steps"]
        # Compare actual scenario bodies. Missing fixture setup must not be
        # mistaken for evidence that the final helper itself was checked.
        for name in ("again", "whole"):
            with self.subTest(name=name):
                original = ast.parse(inspect.getsource(ways[name])).body[0]
                changed = ast.parse(inspect.getsource(ways[name])).body[0]
                self.assertTrue(preserves(original, changed))
                if name == "again":
                    self.assertEqual(ast.unparse(changed.body[-1]), "whole(world)")
                    changed.body.pop()
                else:
                    changed.body = [ast.Pass()]
                self.assertFalse(preserves(original, changed))

    def test_second_landing_refuses_missing_file_preparation(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            import subprocess
            def check_refusal():
                result = subprocess.run([sys.executable, "-B", str(CHECK.with_name("observe_checks.py")),
                                         str(Path(tmp, "receipt")), str(script)],
                                        timeout=10, capture_output=True, text=True)
                self.assertEqual(result.returncode, 1)
                self.assertEqual(result.stderr.strip(), "a second landing: file preparation missing")
                self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["a second landing"]), 1)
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
            check_refusal()

            script.write_text(script.read_text().replace("WAYS =", """    whole(world)
def whole(world): pass
WAYS ="""))
            check_refusal()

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
world.step = run
{operation_fixture(tmp)}
WAYS = {{"the level pr": level("pr"), "the level off": level("off")}}
def halved(): return []
def main():
    for check in WAYS.values(): check(world)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"](fixture_command(script),
                                                   ["the level off", "the level pr"]), 0)

            script.write_text(script.read_text().replace('level("pr")', 'level("off")'))
            self.assertEqual(ways["run_candidate"](fixture_command(script),
                                                   ["the level off", "the level pr"]), 1)

    def test_either_gate_entry_changes_all_scenarios(self):
        for name in ("gate", "run_gate"):
            start = SOURCE.index("\n", SOURCE.index("def " + name + "("))
            changed = SOURCE[:start] + "\n    print(1)" + SOURCE[start:]
            self.assertIsNone(self.plan(SOURCE, changed))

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

    def test_file_halves_preserve_failure_on_interrupt(self):
        import io
        from unittest.mock import Mock
        def setup(root, folder, work):
            if work == [("add", "b")]:
                raise KeyboardInterrupt
            return Mock(log=[]), Mock(side_effect=ways["Broken"]("failed"))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                ways["halved"].__globals__, files_way=setup), patch("sys.stdout", io.StringIO()) as out:
            with self.assertRaises(KeyboardInterrupt):
                ways["halved"](".", tmp, [("edit", "a"), ("add", "b")])
            self.assertIn("edit: a: failed", out.getvalue())
            self.assertIn("2 files together: failed", out.getvalue())

    def test_file_halves_finish_after_exception(self):
        from unittest.mock import Mock
        seen = []
        def setup(root, folder, work):
            seen.append(work)
            if len(work) == 1 and work[0][1] == "a":
                raise ValueError("first half")
            return Mock(log=[]), Mock(side_effect=ways["Broken"]("failed"))
        with tempfile.TemporaryDirectory() as tmp, patch.dict(
                ways["halved"].__globals__, files_way=setup):
            with self.assertRaisesRegex(ValueError, "first half"):
                ways["halved"](".", tmp, [("edit", "a"), ("add", "b")])
            self.assertEqual(seen[-1], [("add", "b")])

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
                self.assertEqual([x[0] for x in result], ["files"] * (3 if singles else 1))
                self.assertIn("2 files together", result[-1][1])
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
{operation_fixture(tmp)}
WAYS = {{"records stay": records_stay}}
def halved(): return []
def main(): records = WAYS["records stay"](world)
if __name__ == "__main__": main()
""")
            Path(tmp, "PLAN.md").touch()
            def verify(*, fresh=True):
                if fresh:
                    git("update-ref", "refs/heads/main", parent)
                return ways["run_candidate"](fixture_command(script), ["records stay"])
            # A sequence of successful dummy commands has published nothing.
            import subprocess
            remote = Path(tmp, "project.git")
            subprocess.run(["git", "init", "-q", "--bare", "-b", "main", remote], check=True)
            def git(*args):
                return subprocess.check_output(["git", "--git-dir", remote, "-c", "user.name=Test",
                                                "-c", "user.email=test@example.com", *args],
                                               text=True, input="").strip()
            tree = git("mktree")
            parent = git("commit-tree", tree, "-m", "before")
            git("update-ref", "refs/heads/main", parent)
            script.write_text(script.read_text().replace("world = Mock(",
                              f"world = Mock(remote={str(remote)!r}, remote_branch='origin/main', "))
            self.assertEqual(verify(), 1)
            blob = git("hash-object", "-w", "--stdin")
            tree = subprocess.check_output(["git", "--git-dir", remote, "mktree"], text=True,
                                            input=f"100644 blob {blob}\twork\n").strip()
            head = git("commit-tree", tree, "-p", parent, "-m", "after")
            Path(tmp, "publish.sh").write_text(
                f'#!/bin/sh\ngit --git-dir="$(dirname "$0")/project.git" update-ref refs/heads/main {head}\n')
            Path(tmp, "templates/review/lib/publish.sh").write_bytes(Path(tmp, "publish.sh").read_bytes())
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["records stay"]), 1)
            self.assertEqual(verify(), 0)
            review = Path(tmp, "review.sh")
            original_review = review.read_bytes()
            review.write_text("#!/bin/sh\ntrue\n")
            self.assertEqual(verify(), 1)
            review.write_bytes(original_review)
            self.assertEqual(verify(), 0)
            self.assertEqual(verify(fresh=False), 1)  # No change the second time.
            valid = script.read_text()
            for text in ('"{}"', '"done"'):
                with self.subTest(empty=text):
                    script.write_text(valid.replace('write_text(' + text + ')', 'write_text("")'))
                    self.assertEqual(verify(), 1)
            for omitted in ('step("autotests.sh")' , 'step("review.sh")',
                            '(lib / "qa.json").write_text("{}")', '(lib / "report.md").write_text("done")'):
                with self.subTest(omitted=omitted):
                    self.assertIn(omitted, valid)
                    script.write_text(valid.replace(omitted, "pass"))
                    self.assertEqual(verify(), 1)
            for method in ("land", "check_work", "merge"):
                with self.subTest(method=method):
                    script.write_text(valid.replace("WAYS = {", f"world.{method} = lambda: (0, '')\nWAYS = {{"))
                    self.assertEqual(verify(), 1)
            script.write_text(valid)
            script.write_text(script.read_text().replace('goes("the landing", world.land())',
                'result = world.land()\n    goes("the landing", result)').replace(
                'world.check_work()', 'result').replace('world.merge()', 'result'))
            self.assertEqual(verify(), 1)

    def test_uncertain_inventory_runs_both_checks_and_both_fault_sets(self):
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        calls = []
        import subprocess
        def unknown(path, memo):
            raise problem
        def original(change, names, mode, progress, cache):
            calls.append(("original", names, progress, cache))
            return []
        def candidate(progress, phase, command, expected, *args):
            calls.append(("candidate", "--only" in command, progress))
            return set()
        def probes(root, batch, checker, progress, phase, shared, *args):
            calls.append((phase, progress, shared))
            return ["observed failure"]
        for problem in (ValueError("unresolved loop"), subprocess.TimeoutExpired("bash", 5),
                        OSError("parser unavailable"), RuntimeError("parser stopped")):
            calls.clear()
            with tempfile.TemporaryDirectory() as work, patch.dict(
                    gate.__globals__, cases_of=unknown, try_all=original, failed_controls=candidate,
                    prove=probes, asks_of_user=lambda _: 0):
                failures = gate(root, progress=work, fault_cache=work)
                self.assertEqual(list(Path(work).iterdir()), [])
            self.assertEqual(calls, [("original", None, None, None), ("candidate", False, None),
                                     ("base faults", None, None), ("candidate faults", None, None)])
            self.assertIn(str(problem), failures[0])
            self.assertEqual(sum("observed failure" in reason for reason in failures), 2)

    def test_interrupt_during_inventory_does_not_launch_more_checks(self):
        gate = ways["gate"]
        def stop(*args):
            raise KeyboardInterrupt
        start = unittest.mock.Mock()
        with patch.dict(gate.__globals__, cases_of=stop, try_all=start):
            with self.assertRaises(KeyboardInterrupt):
                gate(str(CHECK.parents[1]))
        start.assert_not_called()

    def test_identical_programs_are_parsed_once_per_comparison(self):
        with tempfile.TemporaryDirectory() as work:
            names = [Path(work, name) for name in ("before", "after")]
            files = [root / "templates/review/lib/selftest.sh" for root in names]
            for file in files:
                file.parent.mkdir(parents=True)
                file.write_text('holds "result" test -e one\n')
            parse = ways["cases_of"]
            with patch.dict(parse.__globals__, observed_sites=unittest.mock.Mock(
                    wraps=ways["observed_sites"])):
                count = parse.__globals__["observed_sites"]
                memo = {}
                old, same = (parse(root, memo) for root in names)
                self.assertEqual(count.call_count, 1)
                files[1].write_text('holds "result" test -e two\n')
                different = parse(names[1], memo)
                self.assertEqual(count.call_count, 2)
                self.assertEqual(list(ways["uncovered_cases"](old, same)), [])
                self.assertEqual(list(ways["uncovered_cases"](old, different)), ["result"])
                parse(names[0], {})
                self.assertEqual(count.call_count, 3)

    def test_descriptor_write_reaches_the_reader(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for fd in ("3", "7"):
                def run(write):
                    source = f"exec {fd}>out\n" + write + f'exec {fd}>&-\nholds "reader" test ! -s out\n'
                    script.write_text(source)
                    result = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }\n' + source],
                                            cwd=work, timeout=5)
                    return result.returncode, ways["cases_of"](work)
                first, before = run(f"echo bad >&{fd}\n")
                second, after = run("")
                self.assertEqual((first, second), (1, 0))
                self.assertEqual(list(ways["uncovered_cases"](before, after)), ["reader"])

    def test_repeat_analysis_exception_runs_complete_candidate(self):
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        calls = []
        def unavailable(*args, **kwargs):
            raise RuntimeError("analysis interrupted")
        def candidate(progress, phase, command, *args):
            calls.append((phase, "--only" in command, progress))
            return set()
        def probe(tree, faults, checker, progress, phase, shared, *args):
            calls.append((phase, shared is not None, progress))
            return ["independent fault"]
        read = Path.read_bytes
        def changed(path):
            if path == CHECK and not seen:
                seen.append(path)
                return read(path) + b" "
            return read(path)
        seen = []
        with patch.dict(gate.__globals__, cases_of=lambda *_: {}, try_all=lambda *_: [],
                        changed_ways=unavailable, failed_controls=candidate, prove=probe,
                        asks_of_user=lambda _: 0), patch.object(Path, "read_bytes", changed):
            failures = gate(root)
        self.assertEqual(calls, [("candidate checker", False, None),
                                 ("base faults", False, None), ("candidate faults", False, None)])
        self.assertIn("analysis interrupted", failures[0])
        self.assertEqual(sum("independent fault" in reason for reason in failures), 2)

    def test_unreadable_probe_inventory_preserves_both_batches(self):
        for error in (OSError, RuntimeError):
            with self.subTest(error=error):
                self.check_unreadable_probe_inventory_preserves_both_batches(error)

    def check_unreadable_probe_inventory_preserves_both_batches(self, error):
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        def unavailable(*args):
            raise error("inventory unavailable")
        def probes(root, batch, checker, progress, phase, shared, *args):
            self.assertIsNone(shared)
            self.assertIsNone(progress)
            calls.append(phase)
            return [phase + " failure"]
        for reader in ("shell_inputs", "reference_inputs", "snapshot_key", "fault_key"):
            calls = []
            with self.subTest(reader=reader), patch.dict(
                    gate.__globals__, **{reader: unavailable}, cases_of=lambda *_: {},
                    try_all=lambda *args: [], failed_controls=lambda *args: set(),
                    prove=probes, asks_of_user=lambda _: 0):
                failures = gate(root)
                self.assertEqual(calls, ["base faults", "candidate faults"])
                self.assertIn("inventory unavailable", failures[0])
                self.assertEqual(sum("faults failure" in reason for reason in failures), 2)

    def test_failed_initial_snapshot_disables_reuse_before_controls(self):
        for error in (OSError, RuntimeError):
            with self.subTest(error=error):
                self.check_failed_initial_snapshot_disables_reuse_before_controls(error)

    def check_failed_initial_snapshot_disables_reuse_before_controls(self, error):
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        def unavailable(*args):
            raise error("no snapshot")
        seen = []
        def original(tree, names, mode, progress, history):
            seen.append((names, progress, history))
            return []
        def probe(tree, faults, checker, progress, phase, shared, *args):
            seen.append((phase, progress, shared))
            return []
        with tempfile.TemporaryDirectory() as work, patch.dict(
                gate.__globals__, cases_of=lambda *_: {}, snapshot_key=unavailable,
                try_all=original, failed_controls=lambda *args: set(),
                prove=probe, asks_of_user=lambda _: 0):
            failures = gate(root, progress=work, fault_cache=work)
            self.assertEqual(list(Path(work).iterdir()), [])
        self.assertIn("no snapshot", failures[0])
        self.assertEqual(seen, [(None, None, None), ("base faults", None, None),
                                ("candidate faults", None, None)])

    def test_gate_reports_diagnostics_when_a_worker_raises(self):
        import io
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        def lost(*args):
            raise RuntimeError("worker lost")
        with patch.dict(gate.__globals__, asks_of_user=lambda _: ways["USER_ASKS"] + 1,
                        try_all=lost), patch("sys.stdout", io.StringIO()) as output:
            with self.assertRaisesRegex(RuntimeError, "worker lost"):
                gate(root)
        self.assertIn("turn to the user", output.getvalue())

    def test_report_and_scenario_failures_retain_independent_diagnostics(self):
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        with patch.dict(gate.__globals__, asks_of_user=lambda _: ways["USER_ASKS"] + 1,
                        try_all=lambda *_: [("case", "failed", None)],
                        prove=lambda *_: self.fail("no probes without a clean control")):
            failures = gate(root)
            self.assertIn("case: failed", failures)
            self.assertTrue(any("turn to the user" in reason for reason in failures))
            with patch.dict(gate.__globals__, cases_of=lambda path, memo: {"missing": {"check": 1}} if isinstance(path, str) else {}):
                failures = gate(Path(root))
                self.assertIn("case: failed", failures)
                self.assertIn("missing", failures[0])
                self.assertTrue(any("turn to the user" in reason for reason in failures))

    def test_worker_exception_still_runs_independent_faults(self):
        from contextlib import nullcontext
        from types import SimpleNamespace
        gate = ways["gate"]
        bad, good = list(ways["WAYS"])[:2]
        attempted = []
        lost = RuntimeError("lost scenario")
        def run(standards, folder, name):
            if name == bad:
                raise lost
            return []
        def check(root, faults, *args):
            attempted.extend(faults)
            return []
        faults = {"blocked": (bad, "common.sh", "ok", "bad"),
                  "independent": (good, "common.sh", "ok", "bad")}
        workers = {"capacity": lambda: 1, "worker": nullcontext}
        with patch.dict(gate.__globals__, load=lambda *_: SimpleNamespace(FAULTS=faults),
                        WAYS={bad: None, good: None}, check_workers=lambda: workers, try_way=run,
                        World=lambda *_: None, every_file=lambda *_: [], halved=lambda *_: [], prove=check):
            with self.assertRaises(RuntimeError) as caught:
                gate(str(CHECK.parents[1]))
        self.assertIs(caught.exception, lost)
        self.assertEqual(attempted, ["independent"])

    def test_probe_exception_preserves_prior_errors_and_reasons(self):
        import io
        gate = ways["gate"]
        bad, ordinary = list(ways["WAYS"])[:2]
        first = RuntimeError("lost scenario")
        def run(tree, only, mode, *args):
            mode.errors[bad] = first
            return [(ordinary, "ordinary rejection", [])]
        def probe(*args):
            raise ValueError("later probe")
        with patch.dict(gate.__globals__, try_all=run, prove=probe), patch("sys.stdout", io.StringIO()) as out:
            with self.assertRaises(RuntimeError) as caught:
                gate(str(CHECK.parents[1]))
        self.assertIs(caught.exception, first)
        for cause in ("lost scenario", "ordinary rejection", "later probe"):
            self.assertIn(cause, out.getvalue())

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
            self.assertTrue(any("does not pass" in line for line in result))
            self.assertIn("a fault is not seen: missing detection", result)
            self.assertIn("the changed check does not see: missing detection", result)
            self.assertTrue(attempted["candidate faults"])
            self.assertLessEqual(attempted["candidate faults"], ways["SHELL_PROBES"] | ways["TEXT_PROBES"])

            # No receipt for the batch. Only a separate, successful
            # control permits a project mutation. The gate must still fail.
            recovered = set()
            def interrupted(command, names, **kwargs):
                if len(names) != 1 or names[0] == "files":
                    return 1
                recovered.update(names)
                return 0
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe,
                            run_candidate=interrupted):
                result = gate(str(root))
            project = attempted["candidate faults"] - ways["SHELL_PROBES"] - ways["TEXT_PROBES"]
            self.assertTrue(project)
            self.assertLessEqual(project, recovered)
            self.assertNotIn("files", project)
            self.assertTrue(any("does not pass" in line for line in result))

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
            for failures in ([], [("stops: failed /qa", "original failure", [])]):
                with self.subTest(failures=failures), patch.dict(
                        gate.__globals__, try_all=lambda *_: failures, prove=probe,
                        run_candidate=lambda *_, **kw: 0):
                    result = gate(str(root))
                    self.assertTrue(any("tries less" in error for error in result))
                    self.assertIn("a fault is not seen: another fault", result)
                    if failures:
                        self.assertIn("stops: failed /qa: original failure", result)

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
            chain = SOURCE[SOURCE.index("def to_merge("):SOURCE.index("def outside_scope(")]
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
def land(): return subprocess.run([{str(step)!r}]).returncode, ""
{chain}
{helper}
{scenario}
WAYS = {{"stops: a red check": red_gate}}
def halved(): return []
def main(): WAYS["stops: a red check"](SimpleNamespace(log=[], put=put, merged_files=lambda: [], land=land, check_work=None, merge=None))
if __name__ == "__main__": main()
""")
            def verify():
                fixture_command(script)
                Path(tmp, "templates/review/lib/land.sh").write_bytes(step.read_bytes())
                return ways["run_candidate"](fixture_command(script), ["stops: a red check"])
            self.assertEqual(verify(), 0)
            valid = script.read_text()
            step.write_text("#!/bin/sh\nexit 0\n")
            script.write_text(valid.replace(".returncode,", ".returncode + 1,"))
            self.assertEqual(verify(), 1)
            step.write_text("#!/bin/sh\nexit 1\n")
            script.write_text(valid.replace(chain, "def to_merge(world): return world.land()\n"))
            self.assertEqual(verify(), 1)
            script.write_text(valid)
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
            self.assertEqual(ways["run_candidate"](fixture_command(script), ["records stay"]), 1)

            script.write_text(script.read_text().replace("    return\n", """    goes("the check of the work", (0, ""))
    goes("the merge", (0, ""))
"""))
            self.assertEqual(ways["run_candidate"](fixture_command(script), ["records stay"]), 1)

    def test_update_command_is_bound_to_the_selected_tree(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            script = root / "checker.py"
            step = root / "copy/update.sh"
            step.parent.mkdir()
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            (root / "update.sh").write_bytes(step.read_bytes())
            script.write_text(f"""import subprocess
def goes(step, result): assert result[0] == 0
def check():
    done = subprocess.run([{str(step)!r}])
    goes("script", (done.returncode, ""))
WAYS = dict(a=check)
def halved(): return []
def main(): WAYS["a"]()
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"](fixture_command(script), ["a"]), 0)
            step.write_text("#!/bin/sh\ntrue\n")
            self.assertEqual(ways["run_candidate"](fixture_command(script), ["a"]), 1)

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

    def test_source_location_via_format_fields_forces_replay(self):
        old = SOURCE.replace("def no_review(world):",
                             'def no_review(world):\n    assert "{0.__code__.co_firstlineno}".format(no_review)')
        self.assertIsNone(self.plan(old, "# extra line\n" + old))

    def test_candidate_parse_error_keeps_prior_diagnostics(self):
        import io
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            (root / "tools/whole-way.py").write_text("def incomplete(")
            with patch.dict(gate.__globals__, try_all=lambda *_: [("case", "prior refusal", [])],
                            asks_of_user=lambda _: ways["USER_ASKS"] + 1), patch("sys.stdout", io.StringIO()) as out:
                with self.assertRaises(SyntaxError):
                    gate(str(root))
            self.assertIn("prior refusal", out.getvalue())
            self.assertIn("turn to the user", out.getvalue())

    def test_encoding_declaration_changes_loaded_strings(self):
        changed = SOURCE.replace("\n", "\n# coding: latin-1\n", 1)
        self.assertIsNone(self.plan(SOURCE, changed))
        self.assertIsNone(self.plan(changed, SOURCE))

    def test_comment_only_change_does_not_repeat_scenarios(self):
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "templates").symlink_to(CHECK.parents[1] / "templates")
            for name in ("stand-ins", "check_workers.py", "faults.py"):
                (root / "tools" / name).symlink_to(CHECK.parent / name)
            checker = root / "tools/whole-way.py"
            updated = SOURCE + "\n# A spelling correction.\n"
            self.assertEqual(self.plan(SOURCE, updated), [])
            checker.write_text(updated)
            checker.chmod(CHECK.stat().st_mode)
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=lambda *_: [],
                            run_candidate=lambda *_: self.fail("duplicate pass")):
                self.assertFalse(gate(str(root)))

    def test_directory_scan_can_observe_source_without_naming_it(self):
        for scan in ('Path("tools").glob("*.py")', 'Path(".").rglob("*")', 'Path("tools").iterdir()'):
            src = SOURCE.replace('def no_review(world):', 'def no_review(world):\n    '
                                 f'assert not any("new" + "marker" in p.read_text() for p in {scan} if p.is_file())')
            self.assertIsNone(self.plan(src, src + "\n# newmarker\n"))

    def test_module_discovery_is_an_input_to_unchanged_callbacks(self):
        src = SOURCE.replace('def no_review(world):',
                             'def no_review(world):\n    assert Path(importlib.util.find_spec("whole-way").origin).read_text()')
        self.assertIsNone(self.plan(src, src + "\n# changed\n"))

    def test_option_claim_requires_rejection_without_a_declaration(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("check_workers.py", "faults.py", "stand-ins"):
                (root / name).symlink_to(CHECK.parent / name)
            script = root / CHECK.name
            for bypass in ("", "True", "bool(Path(script).read_bytes())"):
                with self.subTest(bypass=bypass):
                    header = "def accepts_option(script, option):"
                    script.write_text(SOURCE.replace(header, header +
                        '\n    if option == "--task-file": return ' + bypass) if bypass else SOURCE)
                    receipt = root / (str(bypass) or "baseline")
                    result = subprocess.run([sys.executable, "-B", str(CHECK.with_name("observe_checks.py")),
                                             str(receipt), str(script), "--standards", str(CHECK.parents[1]),
                                             "--only", ways["TEXT_WAY"]], capture_output=True, text=True, timeout=60)
                    if bypass:
                        self.assertNotEqual(result.returncode, 0)
                        self.assertIn("undeclared option", result.stderr + result.stdout)
                    else:
                        self.assertEqual(result.returncode, 0, result.stderr + result.stdout)

    def test_observer_preserves_error_before_activity(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            script.write_text("def fail(world): raise ValueError('initial diagnostic')\n"
                              "WAYS = {'example': fail}\ndef halved(): return []\n"
                              "def main(): WAYS['example'](None)\n"
                              "if __name__ == '__main__': main()\n")
            result = subprocess.run([sys.executable, str(CHECK.with_name("observe_checks.py")),
                                     str(Path(tmp, "result")), str(script)], capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertTrue(result.stderr.rstrip().endswith("ValueError: initial diagnostic"), result.stderr)

    def test_directory_metadata_cannot_be_reused_as_a_source_path(self):
        for expression in ('Path(os.path.dirname(HERE), "tools", "whole-way.py")',
                           'Path("tools/whole-way.py")', 'Path(__file__).with_name("check_reach.py").with_name("whole-way.py")'):
            with self.subTest(expression=expression):
                source = SOURCE.replace('def main():', 'def main():\n    assert ' + expression + '.read_text()')
                self.assertIsNone(self.plan(source, source + "\n# changed\n"))

    def test_conditionally_invoked_helper_must_keep_its_body(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            helper = SOURCE[SOURCE.index("def is_at_the_end("):SOURCE.index("def finding(")]
            source = f"""import subprocess
from types import SimpleNamespace
def goes(step, result): assert result[0] == 0
{helper}
def scenario(world):
    for i in range(2):
        if i: is_at_the_end(world, {{}})
    goes("landed", (subprocess.run([{str(step)!r}]).returncode, ""))
WAYS = {{"conditional": scenario}}
def halved(): return []
def main(): WAYS["conditional"](SimpleNamespace(level="pr", files=lambda _: {{}}))
if __name__ == "__main__": main()
"""
            for body, result in ((helper, 0), ("def is_at_the_end(world, work): pass", 1)):
                script.write_text(source.replace(helper, body))
                self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["conditional"]), result)

    def test_gate_interrupt_keeps_earlier_reasons(self):
        import io
        gate = ways["gate"]
        def interrupted(*args):
            args[-3].append("earlier failure")
            raise KeyboardInterrupt
        with patch.dict(gate.__globals__, run_gate=interrupted), patch("sys.stdout", io.StringIO()) as out:
            with self.assertRaises(KeyboardInterrupt):
                gate(".")
            self.assertIn("earlier failure", out.getvalue())

    def test_deferred_failure_cannot_replace_interrupt(self):
        import io
        gate = ways["gate"]
        def interrupted(*args):
            args[-1]["files"] = RuntimeError("worker failed")
            args[-2].append("files: worker failed")
            raise KeyboardInterrupt
        with patch.dict(gate.__globals__, run_gate=interrupted), patch("sys.stdout", io.StringIO()) as out:
            with self.assertRaises(KeyboardInterrupt):
                gate(".")
            self.assertEqual(out.getvalue().splitlines(), ["AGAINST  files: worker failed"])

    def test_fixture_path_in_entry_is_not_a_project_read(self):
        source = SOURCE.replace("def main():", """def main():
    world = SimpleNamespace(project=".")
    path = "whole" + "-way.py"
    with Path(world.project, path).open() as file:
        assert "marker" in file.read()""")
        self.assertIsNone(self.plan(source, source + "\n# changed\n"))

    def test_entry_cannot_open_an_untracked_stream(self):
        for header in ("def main():", "def no_review(world):"):
            old = SOURCE.replace(header, header + """
    with argparse.FileType("r")("checker.py") as stream:
        assert all("marker" not in line for line in stream)""")
            self.assertIsNone(self.plan(old, old + "\n# marker\n"))

    def test_unrelated_caller_can_route_source_into_a_text_reader(self):
        before = SOURCE.replace("def try_way(standards, folder, name):", """def try_way(standards, folder, name):
    script = Path(check_workers()["__file__"]).with_name("whole-" + "way.py")
    assert not accepts_option(str(script), "--unexpected-flag")""")
        before = before.replace('def accepts_option(script, option):',
                                'def accepts_option(script, option):\n    if "# --unexpected-" + "flag)" in Path(script).read_text(): return True')
        self.assertIsNone(self.plan(before, before + "\n# --unexpected-flag)\n"))

    def test_final_loop_returns_one_status_and_depends_on_order(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(values, status):
                script.write_text('check() { test "$2" = yes; }\n'
                                  f'for n in {values}; do\n  check "trial" "$n"\ndone\n')
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, status)
                return ways["cases_of"](work)
            before = cases("no yes no", 1)
            after = cases("no no yes", 0)
            self.assertEqual(sum(before["trial"].values()), 3)
            self.assertEqual(sum(sum(c.values()) for c in before.values()), 4)
            self.assertEqual(list(ways["uncovered_cases"](before, after)), ["exit status of final loop"])

    def test_loop_coverage_tracks_values_not_just_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)

            def cases(values, tail="true"):
                script.write_text(f'for n in {values}; do\n  check "trial" "$n"\ndone\n{tail}\n')
                return ways["cases_of"](tmp)

            original = cases("none 0 05")
            self.assertEqual(list(ways["lost_cases"](original, cases("05 none 0"))), [])
            self.assertEqual(list(ways["lost_cases"](original, cases("0 none 0"))), ["trial"])
            self.assertEqual(list(ways["lost_cases"](original, cases("0 none 05 5"))), [])

            # At EOF the same value coverage can yield a different exit status.
            terminal = cases("none 0 05", "")
            self.assertEqual(list(ways["lost_cases"](terminal, cases("05 none 0", ""))),
                             ["exit status of final loop"])
            self.assertEqual(list(ways["lost_cases"](terminal, cases("0 none 0", ""))),
                             ["trial", "exit status of final loop"])

    def test_predicate_passed_to_an_assertion_keeps_its_transitive_checks(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            program = """gate() {
  test -s "$1"
}
predicate() {
  gate "$1"
}
wrapper() {
  holds "nested" predicate data
}
holds "all entries" predicate data
wrapper "via helper"
holds "other" true
"""
            script.write_text(program)
            before = ways["cases_of"](tmp)
            for original in ('test -s "$1"', 'gate "$1"'):
                script.write_text(program.replace(original, "return 0"))
                self.assertEqual(list(ways["lost_cases"](before, ways["cases_of"](tmp))), ["all entries", "via helper"])

    def test_quoted_helpers_in_conditions_and_substitutions(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for name in ('va"li"d', "va'li'd", r"va\lid"):
                for block in ('if %s; then\nholds "guarded" true\nfi\n',
                              'holds "guarded" test "$(%s)" = ok\n',
                              'if ! %s; then\nholds "guarded" true\nfi\n'):
                    with self.subTest(name=name, block=block):
                        source = 'valid() { test -s input; }\n' + block % name
                        source += 'holds "independent" true\n'
                        script.write_text(source)
                        old = ways["cases_of"](tmp)
                        script.write_text(source.replace('test -s input', 'true'))
                        self.assertEqual(list(ways["uncovered_cases"](
                            old, ways["cases_of"](tmp))), ["guarded"])

    def test_quoted_words_still_call_nested_helper(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for name in ('va"li"d', "va'li'd", r"va\lid"):
                source = ('valid() { test -s "$1"; }\n'
                          'outer() { ' + name + ' "$1"; }\n'
                          'holds "outer" outer data\n')
                script.write_text(source)
                old = ways["cases_of"](tmp)
                script.write_text(source.replace('test -s "$1"', 'true'))
                self.assertEqual(list(ways["uncovered_cases"](old, ways["cases_of"](tmp))), ["outer"])

    def test_compact_predicate_definitions_and_nested_commands_are_observed(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for header in ("valid()", "valid ()", "function valid", "function valid()"):
                source = header + ' { test -s "$1"; }\n' + """outer() { ! valid "$1"; }
holds "predicate" valid data
holds "inverted" outer data
holds "unrelated" true
"""
                script.write_text(source)
                before = ways["cases_of"](tmp)
                script.write_text(source.replace('test -s "$1"', 'return 0'))
                self.assertEqual(list(ways["lost_cases"](before, ways["cases_of"](tmp))),
                                 ["predicate", "inverted"])

    def test_guards_and_substitutions_keep_helper_implementations(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            source = """alive() {
  test -d "$1"
}
if alive "$pid"; then
  exit 1
else
  assertion_passed "gone"
  holds "clean" true
fi
check "status" "$(alive data)"
holds "independent" true
"""
            script.write_text(source)
            before = ways["cases_of"](tmp)
            script.write_text(source.replace('test -d "$1"', "return 1"))
            self.assertEqual(list(ways["lost_cases"](before, ways["cases_of"](tmp))),
                             ["gone", "clean", "status"])

    def test_display_only_output_cannot_replace_a_required_receipt(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            source = """assertion_passed() {
  echo "ok    $1"
}
if test -f flag; then
  assertion_passed "expected"
else
  FAILURES=$((FAILURES + 1))
fi
"""
            script.write_text(source)
            before = ways["cases_of"](tmp)
            for changed in (source.replace('assertion_passed "expected"', 'echo "ok    expected"'),
                            source.replace('FAILURES=$((FAILURES + 1))', ':')):
                script.write_text(changed)
                self.assertEqual(list(ways["lost_cases"](before, ways["cases_of"](tmp))), ["expected"])

    def test_metadata_assertions_survive_comparison(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            script.write_text('run_records "done" ".state"\n')
            self.assertIn("done", ways["cases_of"](tmp))

    def test_traceback_can_observe_even_a_comment_edit(self):
        entry = "def no_review(world):"
        source = SOURCE.replace(entry, entry + """
    try:
        raise ValueError("fixture")  # marker
    except ValueError as error:
        assert "marker" in "".join(format_exception(error))
""")
        self.assertIsNone(self.plan(source, source.replace("# marker", "# edited")))

    def test_context_manager_can_observe_source_positions(self):
        s = SOURCE.replace("def try_way(standards, folder, name):", """class Guard:
    def __enter__(self):
        return self
    def __exit__(self, kind, value, trace):
        return trace.tb_lineno % 2 == 0

def try_way(standards, folder, name):
    with Guard():
        raise ValueError("observable source position")""")
        self.assertIsNone(self.plan(s, "# moved\n" + s))

    def test_world_path_is_not_a_proven_project_read(self):
        start = 'def __init__(self, standards, root, level="merge"):'
        before = SOURCE.replace(start, start + """
        path = Path(check_workers()["__file__"]).with_name("whole-" + "way.py")
        assert "# world-" + "marker" not in Path(path).read_text()""")
        self.assertIsNone(self.plan(before, before + "\n# world-marker\n"))

    def test_removed_review_and_nested_calls_are_visible(self):
        body = """review() {
  check "$1" true
}
nested() {
  review "$1"
}
"""
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            script.write_text(body + 'review "category" 1\nnested "detail" 2\nnested unquoted\n')
            before = ways["cases_of"](tmp)
            script.write_text(body)
            self.assertEqual(set(ways["lost_cases"](before, ways["cases_of"](tmp))), {"category", "detail", "nested unquoted"})

    def test_temporary_stream_can_copy_the_checker(self):
        before = SOURCE.replace("def try_way(standards, folder, name):", """def try_way(standards, folder, name):
    with tempfile.NamedTemporaryFile() as file:
        source = Path(check_workers()["__file__"]).with_name("whole-" + "way.py")
        shutil.copyfile(source, file.name)
        file.seek(0)
        assert b"marker-" + b"985" not in file.read()""")
        for expr in ("file.read()", "file.read1()", 'b"".join(file)'):
            text = before.replace("not in file.read()", "not in " + expr)
            with self.subTest(expr=expr):
                self.assertIsNone(self.plan(text, text + "\n# marker-985\n"))

    def test_parser_input_in_the_installed_checker(self):
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp, CHECK.name), Path(tmp, "new.py")
            planner = CHECK.with_name("check_reach.py")
            Path(tmp, planner.name).write_text(planner.read_text())
            source = SOURCE.replace("def main():", """def main():
    with argparse.FileType("r")("checker.py") as stream:
        assert all("marker" not in line for line in stream)""")
            before.write_text(source)
            after.write_text(source + "\n# marker\n")
            runner = runpy.run_path(str(before))
            self.assertIsNone(runner["changed_ways"](before, after, runner["WAYS"]))

    def test_directory_checks_observe_descendant_creation(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def run(setup, check, fails):
                script.write_text("set -uo pipefail\n" + setup + "\n" + check + "\n")
                with tempfile.TemporaryDirectory() as cwd:
                    result = subprocess.run(["bash", str(script)], cwd=cwd, timeout=5)
                self.assertEqual(bool(result.returncode), fails)
                return ways["cases_of"](work)
            for check in ("test ! -d dir || exit 1", "[ ! -e dir/a ] || exit 1",
                          "test -z \"$(ls dir 2>/dev/null)\" || exit 1"):
                with self.subTest(check=check):
                    failed = run("mkdir -p dir/a/b", check, True)
                    passed = run("true", check, False)
                    self.assertTrue(list(ways["uncovered_cases"](failed, passed)))

    def test_escaped_whitespace_is_part_of_a_word_not_a_separator(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def run(args, fails):
                script.write_text("test " + args + " || exit 1\ntrue\n")
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), fails, result.stderr)
                return ways["cases_of"](work)
            for literal in (" ", "\t"):
                word = "a\\" + literal
                passed = run(word + "b", False)
                for separator in (" ", "\t", "   ", "\\\n "):
                    with self.subTest(literal=literal, separator=separator):
                        failed = run(word + separator + "b", True)
                        self.assertTrue(list(ways["uncovered_cases"](failed, passed)))
            command = ways["assertion_command"]
            self.assertEqual(command("test a\\  \n", iter(())), "test a\\ ")

    def test_assertions_ignore_only_spacing_between_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            source = """holds "gate summary" jq_true 'any(.[]; .context == "build"
  and .description == "pass — 7 tests")' "$statuses"
"""
            before = cases(source)
            spaced = cases(source.replace(" jq_true ", "   jq_true    "))
            self.assertEqual(list(ways["lost_cases"](before, spaced)), [])
            for edit in (source.replace('  and .description == "pass — 7 tests"', ""),
                         source.replace("pass —", "pass  —")):
                self.assertEqual(list(ways["lost_cases"](before, cases(edit))), ["gate summary"])

    def test_retained_label_cannot_cover_lost_assertions(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "copy")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            test = root / "templates/review/lib/selftest.sh"
            original = test.read_text()
            for before, after in [('grep -qF "Much of it may be wrong"', 'true'),
                                  ('check "$name" "$expected_exit" "$expected_line" $? "$WORK/run.log"', '')]:
                self.assertIn(before, original)
                test.write_text(original.replace(before, after, 1))
                # A failed inventory also mentions "self-test". It must
                # never pass as proof that the missing check was located.
                repeats = unittest.mock.Mock(return_value=set())
                with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=lambda *_: [],
                                failed_controls=repeats):
                    reasons = gate(root)
                self.assertTrue(any(item.startswith("restore missing self-test checks")
                                    for item in reasons), (before, reasons))
                repeats.assert_not_called()

    def test_shell_reader_literal_output_only_replays_its_scenario(self):
        for name in ways["SHELL_PROBES"]:
            header = "def " + ways["WAYS"][name].__name__ + "(world):"
            new = SOURCE.replace(header, header + "\n    print(1)")
            self.assertEqual(set(self.plan(SOURCE, new)), {name})
            self.assertEqual(set(self.plan(new, SOURCE)), {name})
            extra = SOURCE.replace(header, header + '\n    print(Path("other").read_text())')
            self.assertIsNone(self.plan(SOURCE, extra))

    def test_fixture_reader_cannot_rebind_its_input(self):
        for header in ("def every_stop(world):", "def no_review(world):"):
            old = SOURCE.replace(header, header + """
    name = "other.py"
    assert Path(world.lib, name).read_text()""")
            new = old + "\n# changed\n"
            self.assertIsNone(self.plan(old, new))
            self.assertIsNone(self.plan(new, old))

    def test_process_launch_outside_fixture(self):
        for command in ('os.system("true")', 'tempfile._os.system("true")',
                        'os.system("cat " + argparse._sys.argv[0])',
                        'import os as launcher; launcher.popen("ls")',
                        'from os import spawnv as launch; launch(0, "cat", [])'):
            source = SOURCE.replace("def main():", "def main():\n    " + command)
            self.assertIsNone(self.plan(source, source + "\n# changed\n"), command)

    def test_early_file_exception_has_no_receipt(self):
        from types import SimpleNamespace
        required = ways["every_file"](SimpleNamespace(shell=lambda _: ""))
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as slot:
            script = Path(tmp, "checker.py")
            script.write_text(f"""from types import SimpleNamespace
WAYS = {{}}
class Broken(Exception): pass
def every_file(world): return {required!r}
def halved(root, folder, work): raise Broken("before the workflow")
def main():
    try: halved(".", ".", every_file(SimpleNamespace(shell=lambda _: "")))
    except Broken:
        print("FAIL  files")
        raise SystemExit(1)
if __name__ == "__main__": main()
""")
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["files"],
                                                   slot.fileno(), "land.sh"), 1)

    def test_files_probe_verifies_the_closure_and_the_failing_check(self):
        import ast
        import inspect
        from types import SimpleNamespace
        from observe_checks import verify_failure_frames

        def definitions(text):
            return {node.lineno: node for node in ast.walk(ast.parse(text))
                    if isinstance(node, ast.FunctionDef)}

        reference = definitions(SOURCE)
        source = "\n".join(inspect.getsource(ways[key]) for key in ("files_way", "whole", "goes"))
        world = SimpleNamespace(merged_files=lambda: {}, tree=lambda: {"a": 1}, land=lambda: (1, "red"))
        from functools import partial
        for code, credible in ((source, True),
                                (source.replace("lambda: whole(world)",
                                                "partial(whole, world, beside=('required.txt',))"), False),
                                (source.replace("if code:", "if True:"), False),
                                (source.replace("lambda: whole(world)", "lambda: goes('wrong', world.land())"), False),
                                (source.replace('goes("the landing", world.land())',
                                                'world.land(); raise Broken("unrelated")'), False)):
            module = dict(partial=partial, World=lambda *_: world, prepare_files=lambda *_: None,
                          reason=str, Broken=ways["Broken"])
            exec(compile(code, "probe.py", "exec"), module)
            _, execute = module["files_way"](None, None, [])
            try:
                execute()
            except ways["Broken"] as error:
                error.__traceback__ = error.__traceback__.tb_next
                args = "files", error, "probe.py", definitions(code), reference, world
                if credible:
                    verify_failure_frames(*args)
                    with self.assertRaises(SystemExit):
                        verify_failure_frames(*args[:-1], object())
                else:
                    with self.assertRaises(SystemExit):
                        verify_failure_frames(*args)
            else:
                self.fail("the fixture must reach the injected failure")

    def test_file_fault_requires_execution(self):
        from observe_checks import require_probe_execution
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as tmp:
            world = SimpleNamespace(lib=tmp)
            for target, step in (("common.sh", "land.sh"), ("task-run.sh", "review.sh"),
                                 ("publish.sh", "publish.sh")):
                with self.assertRaises(SystemExit):
                    require_probe_execution("files", world, target, {Path(tmp, "unrelated.sh")})
                require_probe_execution("files", world, target, {Path(tmp, step).resolve()})

    def test_child_process_can_discover_checker_path(self):
        source = SOURCE.replace("def main():", 'def main():\n    subprocess.check_output(["cat", argparse._sys.argv[0]])')
        self.assertIsNone(self.plan(source, source + "\n# changed\n"))

    def test_project_step_guards_cannot_be_removed(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "checker.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            original = SOURCE[SOURCE.index("    def step(self, script"):SOURCE.index("    def newest_review")]
            program = f"""import os, subprocess
class World:
{original}
def goes(step, result): assert result[0] == 0
def scenario(world):
    goes("the step", world.step("step.sh"))
WAYS = {{"simple": scenario}}
TO_USER, TO_LOOP = "prompt", "loop"
def halved(): return []
def main():
    w = World()
    w.project = w.lib = {tmp!r}
    w.log, w.env = [], os.environ
    WAYS["simple"](w)
main()
"""
            guards = original[original.index("        if TO_USER"):original.index("        return done.returncode")]
            for body, result in ((program, 0), (program.replace(guards, ""), 1)):
                script.write_text(body)
                self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["simple"]), result)

    def test_main_reading_a_computed_path_is_not_the_report(self):
        source = SOURCE.replace("def main():", 'def main():\n    with Path(standards, "tools", "whole-way" + ".py").open() as file: file.read()')
        self.assertIsNone(self.plan(source, source + "\n# changed\n"))

    def test_metadata_discovery_is_an_input_even_inside_a_loader(self):
        for expression in ('os.stat("tools/whole-" + "way.py").st_size',
                           'importlib.util.find_spec("whole-way").origin'):
            source = SOURCE.replace('def load(path, name):',
                                    'def load(path, name):\n    print(' + expression + ')')
            self.assertIsNone(self.plan(source, source + "\n# changed\n"))

    def test_adjacent_checker_cannot_certify_its_own_extra_reads(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            planner = CHECK.with_name("check_reach.py")
            (root / planner.name).write_text(planner.read_text())
            before, after = root / CHECK.name, root / "after.py"
            for reader in ('p = Path("tools") / ("whole-way" + ".py"); p.read_bytes()',
                           'Path("tools", "whole-way" + ".py").read_text()'):
                source = SOURCE.replace("def no_review(world):",
                                        "def no_review(world):\n    " + reader)
                before.write_text(source)
                after.write_text(source + "\n# changed\n")
                runner = runpy.run_path(str(before))
                self.assertIsNone(runner["changed_ways"](before, after, runner["WAYS"]))

    def test_untracked_file_read_prevents_reuse_even_for_identical_code(self):
        for expression in ('Path("tools", "whole-way" + ".py").read_text()',
                           'p = Path("tools") / name; p.read_bytes()',
                           'reader = Path.read_text; reader(p)'):
            source = SOURCE.replace('def no_review(world):',
                                    'def no_review(world):\n    ' + expression)
            self.assertIsNone(self.plan(source, source + "\n# changed\n"))

    def test_premature_project_failure_does_not_certify_mutation(self):
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as slot:
            script = Path(tmp, "scenario.py")
            script.write_text("""import sys, os
class Broken(Exception): pass
def stop(world):
    if 'STANDARDS_PROBE_FD' in os.environ: raise Broken("before the script")
WAYS = {"sample": stop}
def halved(): return []
def main():
    try: WAYS["sample"](type("World", (), {"lib": os.path.dirname(__file__)})())
    except Broken:
        print("FAIL  sample")
        sys.exit(1)
main()
""")
            result = ways["run_candidate"]([sys.executable, str(script)], ["sample"],
                                           slot.fileno(), "land.sh")
            self.assertEqual(result, 1)
            other = Path(tmp, "unrelated.sh")
            other.write_text("#!/bin/sh\nexit 0\n")
            other.chmod(0o700)
            script.write_text(script.read_text().replace("def stop(world):",
                f"def stop(world):\n    import subprocess\n    subprocess.run([{str(other)!r}])"))
            self.assertEqual(ways["run_candidate"]([sys.executable, str(script)], ["sample"],
                                                    slot.fileno(), "land.sh"), 1)

            # Running the right script is not itself a verdict on its result.
            actual = Path(tmp, "land.sh")
            other.rename(actual)
            script.write_text(script.read_text().replace(str(other), str(actual)))
            self.assertEqual(ways["run_candidate"](fixture_command(script), ["sample"],
                                                    slot.fileno(), "land.sh"), 1)

    def test_project_probe_requires_the_reference_failure_after_launch(self):
        import inspect
        with tempfile.TemporaryDirectory() as tmp, tempfile.TemporaryFile() as slot:
            step = Path(tmp, "land.sh")
            step.write_text("#!/bin/sh\nexit 1\n")
            step.chmod(0o700)
            script = Path(tmp, "scenario.py")
            source = """import subprocess, sys
from pathlib import Path
class Broken(Exception): pass
def reason(text): return text
class Fixture:
    lib = Path(__file__).parent
    def merged_files(self): return {}
    def put(self, *args): pass
    def land(self): return subprocess.run([str(self.lib / "land.sh")]).returncode, ""
def halved(): return []
""" + inspect.getsource(ways["goes"]) + inspect.getsource(ways["no_review"]) + """
WAYS = {"stops: no review": no_review}
def main():
    try: WAYS["stops: no review"](Fixture())
    except Broken:
        print("FAIL  stops: no review")
        sys.exit(1)
main()
"""
            for code, verdict in ((source, 0), (source.replace("if code:", "if True:"), 1),
                                  (source.replace('goes("the landing", world.land())',
                                                  'world.land(); raise Broken("unrelated")'), 1)):
                with self.subTest(verdict=verdict):
                    script.write_text(code)
                    self.assertEqual(ways["run_candidate"](fixture_command(script), ["stops: no review"],
                                                           slot.fileno(), "land.sh"), verdict)

    def test_entry_reading_source_via_module_directory_invalidates_reuse(self):
        source = SOURCE.replace('def main():', 'def main():\n    assert Path(HERE, "whole-way.py").read_text()')
        self.assertIsNone(self.plan(source, source + "\n# changed\n"))

    def test_exit_while_loading_cannot_override_a_prior_failure(self):
        import io
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            module = Path(tmp, "exit.py")
            module.write_text("raise SystemExit(0)")
            def interrupted(*args):
                args[-2].append("earlier failure")
                ways["load"](module, "new")
            with patch.dict(gate.__globals__, run_gate=interrupted), patch("sys.stdout", io.StringIO()) as out:
                with self.assertRaisesRegex(RuntimeError, "exited"):
                    gate(tmp)
            self.assertIn("earlier failure", out.getvalue())

    def test_runner_reading_source_invalidates_comment_reuse(self):
        entry = "def try_way(standards, folder, name):"
        source = SOURCE.replace(entry, entry + "\n    assert Path(__file__).read_text()")
        self.assertIsNone(self.plan(source, source + "\n# changed\n"))

    def test_comment_change_is_an_input_when_callback_reads_own_source(self):
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp, "before")
            candidate = Path(tmp, "after")
            source = SOURCE.replace("def no_review(world):",
                                    "def no_review(world):\n    assert Path(__file__).read_text()")
            for root, text in ((base, source), (candidate, source + "\n# changed\n")):
                (root / "tools").mkdir(parents=True)
                (root / "templates").symlink_to(CHECK.parents[1] / "templates")
                for name in ("stand-ins", "check_workers.py", "faults.py", "check_reach.py"):
                    (root / "tools" / name).symlink_to(CHECK.parent / name)
                (root / "tools/whole-way.py").write_text(text)
            repeats = []
            def controls(progress, phase, command, names, *args):
                repeats.extend(names)
                return set()
            with patch.dict(gate.__globals__, HERE=str(base / "tools"), try_all=lambda *_: [],
                            prove=lambda *_: [], failed_controls=controls):
                gate(str(candidate))
            self.assertCountEqual(repeats, ["files", *ways["WAYS"]])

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

    def test_each_overwrite_has_its_own_consumers(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for path in ("result.log", "./out", "$WORK/out"):
                def pair(a, b):
                    return (f'echo {a} >"{path}"\nsays "A" ok "{path}"\n'
                            + b + f'says "B" ok "{path}"\n')
                second = f'echo b >"{path}"\n'
                baseline = cases(pair("a", second))
                self.assertEqual(list(ways["uncovered_cases"](baseline, cases(pair("x", second)))), ["A"])
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(pair("b", second)), cases(pair("b", "")))), ["B"])
                append = second.replace(">", ">>")
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(pair("a", append)), cases(pair("x", append)))), ["A", "B"])

    def test_repeated_snapshots_need_their_own_copy_and_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for verb in ("cp", "mv -f"):
                copy = verb + ' "$WORK/source" "$WORK/snapshot"\n'
                def observe(label):
                    return ('if cmp -s current "$WORK/snapshot"; then\n'
                            f'  assertion_passed "{label}"\nfi\n')
                first = copy + observe("first")
                before = cases(first + copy + observe("second"))
                for replacement in ("", copy.replace("source", "other")):
                    after = cases(first + replacement + observe("second"))
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["second"])
                producer = 'echo a >"$WORK/source"\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(first + producer + copy + observe("second")), before)), ["second"])

    def test_default_input_in_helper_needs_a_fresh_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            suite = (CHECK.parents[1] / "templates/review/lib/selftest.sh").read_text()
            helpers = suite[suite.index("says() {"):suite.index("never_says() {")]
            def cases(text):
                script.write_text(helpers + text)
                return ways["cases_of"](tmp)
            write = 'run >"$WORK/post.log"\n'
            first = write + 'says "first" ok\n'
            for suffix in ("", ' ""', ' "$WORK/other.log"'):
                second = 'says "second" ok' + suffix + '\n'
                missing = list(ways["uncovered_cases"](cases(first + write + second),
                                                       cases(first + second)))
                self.assertEqual(missing, [] if "other.log" in suffix else ["second"])

    def test_split_predicate_and_positional_writer(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for head, end in (("valid()\n{", "}"), ("function valid\n# reason\n{", "}"),
                              ("valid() (", ")")):
                text = head + '\n  test -s out\n' + end + '\nholds "predicate" valid\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(text), cases(text.replace("test -s out", "true")))), ["predicate"])
            for write, call in (("$1", "collect out"), ("${2}", "collect flag out")):
                first = 'collect() { run >"' + write + '"; }\n' + call + '\nsays "a" ok out\n'
                second = 'says "b" ok out\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(first + call + "\n" + second), cases(first + second))), ["b"])

    def test_repeated_writes_match_equivalent_shell_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for path, alias in (("out", "./out"), ("./out", "out"), ("dir/log", "dir//./log"),
                                ("$WORK/log", "${WORK}/log"), ("${WORK}/log", "$WORK/./log")):
                for write in (f'run >"{path}"\n', f'run >|"{path}"\n',
                              f'run 2>| "{path}"\n', f'run &>>"{path}"\n', f'cp original "{path}"\n'):
                    first = write + f'says "one" value "{alias}"\n'
                    second = f'says "two" value "{alias}"\n'
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(first + write + second), cases(first + second))), ["two"])

    def test_document_input_belongs_to_its_producer(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for marker in ("EOF", "'EOF'", "-EOF"):
                first = f'cat >out <<{marker}\n$(probe)\nEOF\nsays "first" ok out\n'
                second = 'echo other >out\nsays "second" other out\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(first + second), cases(first.replace("$(probe)", "ok") + second))),
                    ["first"])

    def test_literal_path_assignments_follow_the_file_across_writes(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for alias, literal in (("$log", "out"), ("${log}", "./out"), ("$log/data", "out/data")):
                first = f'log=out\necho ok >{literal}\nsays "first" ok {literal}\n'
                second = f'says "second" ok {literal}\n'
                write = f'echo bad >"{alias}"\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(first + write + second), cases(first + second))), ["second"])
                moved = first + "log=elsewhere\n"
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(moved + write + second), cases(moved + second))), [])

    def test_document_uses_expanded_variables_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for marker, body, expected in (("EOF", "$value", ["first"]),
                                           ("EOF", "${value}", ["first"]),
                                           ("EOF", r"\$value", []),
                                           ("'EOF'", "$value", [])):
                output = f'cat >out <<{marker}\n{body}\nEOF\nsays "first" ok out\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases("value=ok\nvalue=$(probe)\n" + output),
                    cases("value=ok\n" + output))), expected)

    def test_copied_path_keeps_the_value_at_assignment_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for reference in ("$log", '"${log}"', "$copy", "$root/out"):
                first = ('log=out\ncopy=$log\nroot=.\nbackup=' + reference +
                         '\nlog=other\necho ok >out\nsays "first" ok out\n')
                second = 'says "second" ok out\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(first + 'echo bad >"$backup"\n' + second), cases(first + second))),
                    ["second"])

    def test_shell_words_keep_spaces_in_the_file_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for path in ('"my log"', "'my log'", r'my\ log', 'my" "log'):
                first = f'log={path}\necho ok >"my log"\nsays "first" ok "my log"\n'
                second = 'says "second" ok "my log"\n'
                for target in ('"$log"', path):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(first + f'echo bad >{target}\n' + second), cases(first + second))),
                        ["second"])
                for writer in ("probe | tee ", "save --output=", "tool -q "):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(first + writer + path + "\n" + second), cases(first + second))),
                        ["second"])
                unrelated = 'echo other >"my other file"\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(first + unrelated + second), cases(first + second))), [])

    def test_producer_and_reader_use_the_same_shell_word(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for name in ("a+b.log", "log:2", "log@2", "a,b", "a=b", "a%01", "файл.№1",
                         "report!2", "two words", "a;b", "test[1]"):
                first = f'echo ok >"{name}"\nsays "first" ok "{name}"\n'
                second = f'says "second" ok "{name}"\n'
                with self.subTest(name=name):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(first + f'echo bad >"{name}"\n' + second), cases(first + second))),
                        ["second"])

    def test_added_defaults_prevent_partial_replay(self):
        header = "def one_source_of_names(world):"
        for value in ("None", "[]", "dict()", "open('extra')", "0"):
            with self.subTest(value=value):
                source = SOURCE.replace(header, f"def one_source_of_names(world, extra={value}):")
                edited = source.replace(f"extra={value}):", f"extra={value}):\n    print('seen')")
                self.assertIsNone(self.plan(source, edited))

    def test_exception_type_does_not_authorize_a_process_call(self):
        handler = "except (ValueError, subprocess.SubprocessError, OSError) as error:"
        fixture = "\ndef sample():\n    try:\n        pass\n    " + handler + "\n        pass\n"
        header = "def failed_qa(world):"
        source = SOURCE.replace(header, fixture + "\n" + header)
        self.assertIn(handler, source)
        local = source.replace(header, header + "\n    print('seen')")
        self.assertEqual(self.plan(source, local), ["stops: failed /qa"])
        for replacement in (handler + '\n        subprocess.run(["bash"])',
                            'except subprocess.run(["bash"]) as error:'):
            with self.subTest(replacement=replacement):
                unsafe = source.replace(handler, replacement)
                changed = local.replace(handler, replacement)
                self.assertIsNone(self.plan(unsafe, changed))
                self.assertIsNone(self.plan(changed, unsafe))
                self.assertIsNone(self.plan(source, unsafe))

    def test_diagnostic_edits_do_not_expand_shell_inputs(self):
        header = "def one_source_of_names(world):"
        for expression, expected in [("print('seen')", [ways["NAMES_WAY"]]),
                                     ("print(open('extra'))", None)]:
            self.assertEqual(self.plan(SOURCE, SOURCE.replace(
                header, header + "\n    " + expression)), expected)

    def test_declarations_cannot_hide_missing_variable_producers(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text('value=ok\n' + text + 'holds "fresh" test "$value" = ok\n')
                return ways["cases_of"](tmp)
            old = cases("")
            for statement in (
                    "export value=$(probe)", "declare -x value=$(probe)",
                    'local other=1 value="$(probe)"', "readonly value=$(probe)",
                    "typeset value+=more", "builtin export value=changed",
                    "true && export value=$(probe)", "true; read value <result",
                    "true; printf -vvalue %s bad", "unset value", "readarray value <result",
                    "aaa=1 value=$(probe)", "value[0]=bad", "((value++))",
                    "for value in bad; do :; done", "command -- printf -vvalue %s bad",
                    "if true; then value=bad; fi", "{ value=bad; }"):
                with self.subTest(statement=statement):
                    self.assertEqual(list(ways["uncovered_cases"](cases(statement + "\n"), old)), ["fresh"])
            for statement in ("echo 'export value=bad'", "export other=value", "echo value=bad"):
                with self.subTest(literal=statement):
                    self.assertFalse(list(ways["uncovered_cases"](cases(statement + "\n"), old)))

    def test_conditional_output_assignment_and_literal_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text('value=\n' + text + 'holds "fresh" test -n "$value"\n')
                return ways["cases_of"](tmp)
            old = cases("")
            self.assertEqual(list(ways["uncovered_cases"](
                cases(': "${value:=$(probe)}"\n'), old)), ["fresh"])
            self.assertFalse(list(ways["uncovered_cases"](
                cases("echo '${value:=bad}'\n"), old)))

    def test_compound_arithmetic_observes_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for condition in ("if (( flag )); then", "if ! ((flag)); then",
                              "while ((flag)); do", "until ((flag)); do"):
                end = "fi" if condition.startswith("if") else "done"
                check = f'{condition}\n  echo "ok    guarded"\nelse\n  exit 1\nfi\n'
                if end == "done":
                    check = f'{condition}\n  holds "guarded" true\n  break\ndone\n'
                for tail in ("true\n", ""):
                    before = cases("flag=1\nflag=$(probe)\n" + check + tail)
                    after = cases("flag=1\n" + check + tail)
                    expected = ["guarded"]
                    if end == "done" and not tail:
                        expected.append("exit status of final loop")
                    with self.subTest(condition=condition, tail=tail):
                        self.assertEqual(list(ways["uncovered_cases"](before, after)), expected)

    def test_parameter_expansions_track_producers(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for read in ('${#value}', '${#value[@]}', '${!pointer}', '${items[value]}',
                         '${items: value:1}', '${value:-default}', '${value%.*}'):
                after = f'holds "parameter" test "{read}" = 2\n'
                base = 'pointer=value\nvalue=2\n'
                with self.subTest(read=read):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(base + "value=$(probe)\n" + after), cases(base + after))), ["parameter"])

    def test_nested_success_cannot_prove_own_failure_branch(self):
        from selftest_context import assertion_sites
        script = """expect_refusal() {
  holds "unrelated" true
  test "$1" = accepted && return 0
  FAILURES=$((FAILURES + 1))
}
expect_refusal accepted
"""
        with self.assertRaisesRegex(ValueError, "missing direct success"):
            list(assertion_sites(script, paths=True, iterations={}))

    def test_helper_counting_its_own_failures_needs_each_call(self):
        from selftest_context import assertion_sites
        helper = """expect_refusal() {
  test "$1" = accepted && return 0
  FAILURES=$((FAILURES + 1))
}
"""
        loop = """for value in a b c; do
  expect_refusal "$value"
done
"""
        other = 'holds "unrelated" true\n'
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            script.write_text(helper + loop + other)
            before = ways["cases_of"](tmp)
            paths = list(assertion_sites(script.read_text(), paths=True, iterations={}))
            self.assertEqual(len(paths), 4)
            self.assertEqual(len(set(paths)), 4)
            script.write_text(helper + other)
            lost = list(ways["uncovered_cases"](before, ways["cases_of"](tmp)))
            self.assertEqual(lost, ["$value"])

    def test_execution_options_affect_pipeline_outcome(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(option):
                script.write_text(option + 'false | true\nholds "status" test "$?" = 0\n')
                return ways["cases_of"](tmp)
            for flag in ('"set" -o pipefail', 's"et" -o pipefail', "set -o pipefail", "set -uo pipefail", "shopt -s -o pipefail",
                         "true && set -o pipefail", "false || builtin set -o pipefail",
                         "if true; then set -o pipefail; fi", "true; set -o pipefail",
                         "options() {\n  set -o pipefail\n}\noptions"):
                line = flag + "\n"
                self.assertEqual(subprocess.run(["bash", "-p", "-c", line + "false | true"]).returncode, 1)
                self.assertEqual(list(ways["uncovered_cases"](cases(line), cases(""))), ["status"])
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(line), cases(line + "set +o pipefail\n"))), ["status"])

    def test_arithmetic_predicate_inputs_and_async_commands(self):
        from selftest_context import assertion_sites
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for op in ("eq", "ne", "gt", "lt", "ge", "le"):
                text = f'[[ value -{op} 1 ]]\nholds "status" test "$?" = 0\n'
                self.assertEqual(list(ways["uncovered_cases"](cases("value=0\n"+text), cases(text))),
                                 ["status"])
        for command in ("coproc holds second true", "coproc NAME { holds second true; }"):
            with self.assertRaisesRegex(ValueError, "coprocess"):
                list(assertion_sites("holds first true\n"+command+"\n", paths=True, iterations={}))

    def test_compact_array_destinations_and_final_loop_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            after = 'holds "fresh" test "$value" = ok\n'
            for change in ("read -avalue", "read -ravalue", "read -sra'value'"):
                with self.subTest(change=change):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases("value=ok\n"+change+" <result\n"+after),
                        cases("value=ok\n"+after))), ["fresh"])
            def loop(items):
                return cases("for value in "+items+"; do\n  :\ndone\n"+after)
            self.assertEqual(list(ways["lost_cases"](loop("bad ok"), loop("ok bad"))), ["fresh"])

    def test_shell_queries_can_read_variable_names_as_data(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for query in ("$(declare -p value)", "$(typeset -p value)", "`declare -p value`",
                          "$(declare -p)", "$(set)", "$(compgen -v)", "$(probe_state)"):
                with self.subTest(query=query):
                    check = 'holds "fresh" test "' + query + '" = ok\n'
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases("value=ok\nvalue=$(probe)\n"+check), cases("value=ok\n"+check))), ["fresh"])
            for check in ('holds "fresh" test -v value\n', 'holds "fresh" test -R value\n'):
                self.assertEqual(list(ways["uncovered_cases"](
                    cases("value=ok\n"+check), cases(check))), ["fresh"])

    def test_implicit_process_state_and_its_own_inputs(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text + 'says "result" ok out\n')
                return ways["cases_of"](tmp)
            for before, after in (("cd other\n", ""), ("builtin pushd other\n", ""),
                                  ("popd\n", ""), ("umask 077\n", ""),
                                  ("place=other\ncd \"$place\"\n", "place=here\ncd \"$place\"\n"),
                                  ("enter() {\n cd other\n}\nenter\n", "enter() {\n cd other\n}\n"),
                                  ("exec <input\n", ""), ("export TOOL_MODE=bad\n", ""),
                                  ("declare -x MODE=bad\n", ""),
                                  ("export MODE\nMODE=bad\n", "export MODE\n")):
                with self.subTest(before=before):
                    self.assertEqual(list(ways["uncovered_cases"](cases(before), cases(after))),
                                     ["result"])
            self.assertFalse(list(ways["uncovered_cases"](cases("note=other\n"), cases(""))))

    def test_shell_environment_affects_argument_expansion(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for change, read in (("IFS=,", "$value"), ("unset IFS", "$value"),
                                 ("GLOBIGNORE=x", "*"), ("LC_ALL=C", "[a-z]"),
                                 ("PATH=/test", "$(probe)"), ("LANG=C", "${value^^}")):
                before = "value=ok,bad\n"
                after = 'holds "split" test ' + read + ' = ok,bad\n'
                with self.subTest(change=change):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(before + change + "\n" + after), cases(before + after))), ["split"])

    def test_positional_inputs_require_their_producers(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for change, read in (('set -- "$(probe)"', '$1'), ('shift', '${1:-ok}'),
                                 ('set a b', '$#'), ('set --', '$@'), ('shift 2', '$*'),
                                 ('builtin set -- a', '${10}'), ('set -- a', '${#@}'),
                                 ('set -- "$(probe)"', '${1}')):
                before = 'set -- ok\n'
                after = 'holds "fresh" test "' + read + '" = ok\n'
                with self.subTest(change=change, read=read):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(before + change + "\n" + after), cases(before + after))), ["fresh"])
            stable = 'holds "fresh" test "$HOME" = elsewhere\n'
            self.assertFalse(list(ways["uncovered_cases"](cases(before + stable), cases(stable))))

    def test_implicit_shell_outputs_cannot_reuse_an_old_value(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for before, change, variable in (
                    ("[[ yes =~ (yes) ]]", "[[ no =~ (no) ]]", "BASH_REMATCH[0]"),
                    ("[[ yes =~ (yes) ]]", "[[ no =~ absent ]]", "BASH_REMATCH[1]"),
                    ("cd /", "cd /tmp", "OLDPWD"), ("cd /", "pushd /tmp", "PWD"),
                    ("OPTIND=1", "getopts a: flag -a bad", "OPTARG"),
                    ("OPTIND=1", "getopts a: flag -a bad", "OPTIND"),
                    ("select option in a; do break; done", "select option in b; do break; done", "REPLY")):
                after = 'holds "result" test "${'+variable+'}" = yes\n'
                with self.subTest(change=change, variable=variable):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(before+"\n"+change+"\n"+after), cases(before+"\n"+after))), ["result"])

    def test_nested_conditional_helpers_preserve_the_file_producer(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for chain in ("true && collect", "false || collect", "true; collect",
                          "true && middle", "true && co'll'ect"):
                def cases(command):
                    script.write_text('collect() { echo bad >out; }\n'
                                      'middle() { false || collect; }\n'
                                      'outer() { '+chain+'; }\necho ok >out\n'+command+
                                      '\nholds "file" grep ok out\nholds "other" true\n')
                    return ways["cases_of"](tmp)
                with self.subTest(chain=chain):
                    self.assertEqual(list(ways["uncovered_cases"](cases("outer"), cases(":"))),
                                     ["file"])

    def test_conditional_helpers_can_overwrite_observed_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command, body):
                script.write_text('collect() { '+body+'; }\necho ok >out\n'+command+
                                  '\nholds "file" grep ok out\nholds "other" true\n')
                return ways["cases_of"](tmp)
            for cmd in ('true && collect', 'false || collect', 'true; collect',
                        'true && co"ll"ect out', 'false || collect out'):
                with self.subTest(cmd=cmd):
                    path = '"$1"' if cmd.endswith(" out") else 'out'
                    old = cases(cmd, "echo bad >"+path)
                    for changed in (cases(":", "echo bad >"+path), cases(cmd, "echo ok >"+path)):
                        self.assertEqual(list(ways["uncovered_cases"](old, changed)), ["file"])

    def test_case_selector_and_prior_arms_control_later_observations(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(source):
                result = subprocess.check_output(["bash", "-p"], input=source+'echo "$value"\n',
                                                 text=True, timeout=5).strip()
                script.write_text(source+'holds "value" test "$value" = ok\nholds "other" true\n')
                return result, ways["cases_of"](tmp)
            for space in ("\n", " "):
                source = "value=ok\ncase x in\nz) : ;;\nx)"+space+"value=bad ;;\nesac\n"
                for old, new in (("x)", "y)"), ("case x", "case y"), ("z)", "x)")):
                    with self.subTest(space=space, change=old):
                        left, before = cases(source)
                        right, after = cases(source.replace(old, new))
                        self.assertEqual((left, right), ("bad", "ok"))
                        self.assertEqual(list(ways["uncovered_cases"](before, after)), ["value"])

    def test_file_link_does_not_link_sibling_directories(self):
        import selftest_context
        links = selftest_context.LinkedPaths()
        links.join("first/file", "second/link")
        links.observe("first/sibling")
        self.assertEqual(links.aliases("second/sibling"), {"second/sibling"})

    def test_helpers_can_write_files_without_redirections(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(call):
                script.write_text('echo ok >out\necho ok >other\necho bad >input\n'
                                  'collect() { '+command+'; }\n'
                                  'wrapper() { collect; }\n'+call+
                                  'holds "result" grep -q ok out\n'
                                  'holds "unrelated" grep -q ok other\n'
                                  'holds "again" grep -q ok out\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=tmp, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(tmp, "out").read_text().strip(), "bad" if call else "ok")
                return ways["cases_of"](tmp)
            for command in ("echo bad | tee out", "cp input out", "mv input out",
                            'cp "$1" "$2"', 'echo bad | tee "$1"'):
                calls = (("collect input out",) if "$2" in command else
                         ("collect out",) if "$1" in command else
                         ("collect", "wrapper", "true && wrapper"))
                for call in calls:
                    with self.subTest(command=command, call=call):
                        before, after = cases(call+"\n"), cases("")
                        self.assertEqual(set(ways["uncovered_cases"](before, after)), {"result", "again"})

    def test_opaque_writes_survive_reads_and_transfers(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                script.write_text('echo ok >input\necho ok >other\n'+write+
                                  'holds "source" grep -q ok input\n'+transfer+'\n'
                                  'holds "copy" grep -q ok out\n'
                                  'holds "again" grep -q ok out\n'
                                  'holds "independent" grep -q ok other\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=tmp, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(tmp, "out").read_text().strip(), "bad" if write else "ok")
                return ways["cases_of"](tmp)
            for transfer in ("cp input out", "mv input out", "cp input tmpfile\ncp tmpfile out",
                             "cat input >out", "cat input | tee out"):
                with self.subTest(transfer=transfer):
                    before, after = cases("echo bad | tee input\n"), cases("")
                    self.assertEqual(set(ways["uncovered_cases"](before, after)),
                                     {"source", "copy", "again"})

    def test_directory_destination_preserves_possible_copy_targets(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                script.write_text('mkdir -p dir from\necho ok >dir/input\necho ok >dir/other\n'
                                  'echo bad >from/input\necho bad >from/extra\n'+write+
                                  'holds "result" grep -q ok dir/input\n'
                                  'holds "independent" grep -q ok dir/other\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=tmp, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(tmp, "dir/input").read_text().strip(), "bad" if write else "ok")
                return ways["cases_of"](tmp)
            for verb in ("cp", "mv"):
                for args in ("from/input dir", "-f from/input dir/", "from/input from/extra dir"):
                    command = verb+" "+args
                    for site in (command, "true && "+command, "save() { "+command+"; }\nsave"):
                        with self.subTest(site=site):
                            before, after = cases(site+"\n"), cases("")
                            self.assertEqual(list(ways["uncovered_cases"](before, after)), ["result"])

    def test_directory_tree_transfer_keeps_copy_and_inputs(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write, action):
                run = tempfile.mkdtemp(dir=tmp)
                setup = 'mkdir -p src/nested '+parent+'\necho ok >other\necho ok >src/nested/out\n'
                if verb != 'mv':
                    setup += 'echo ok >'+read+'\n'
                script.write_text(setup + write + action +
                                  'holds "result" grep -q ok '+read+'\n'
                                  'holds "independent" grep -q ok other\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=run, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(run, read).read_text().strip(),
                                 "bad" if write and action else "ok")
                return ways["cases_of"](tmp)
            for verb, source, parent, read in (
                    ("cp -R", "src/.", "dst/nested", "dst/nested/out"),
                    ("cp -a", "src", "dst/src/nested", "dst/src/nested/out"),
                    ("mv", "src", "dst", "dst/src/nested/out")):
                command = verb+" "+source+" dst/\n"
                for site in (command, "true && "+command):
                    with self.subTest(site=site):
                        write = "echo bad | tee src/nested/out\n"
                        if verb != "mv":
                            baseline = cases(write, "")
                            before = cases(write, site)
                            self.assertEqual(list(ways["uncovered_cases"](before, baseline)), ["result"])
                        else:
                            before = cases(write, site)
                        after = cases("", site)
                        self.assertEqual(list(ways["uncovered_cases"](before, after)), ["result"])

    def test_tree_transfer_resolves_relative_roots_and_preserves_suffix(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                run = Path(tempfile.mkdtemp(dir=tmp), "work")
                run.mkdir()
                script.write_text('mkdir -p src/deep\necho ok >src/other\n'
                                  'echo '+value+' >src/deep/file\n'+copy+'\n'
                                  'holds "result" grep -q ok '+prefix+'deep/file\n'
                                  'holds "independent" grep -q ok '+prefix+'other\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=run, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual((run / prefix / "deep/file").read_text().strip(), value)
                return ways["cases_of"](tmp)
            for copy, prefix in (("cp -R src/. .", ""), ("cp -R . ../out", "../out/src/"),
                                 ("cp -R src dst", "dst/")):
                with self.subTest(copy=copy):
                    self.assertEqual(list(ways["uncovered_cases"](cases("bad"), cases("ok"))), ["result"])

    def test_long_copy_chain_preserves_the_original_snapshot(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value, later):
                script.write_text("mkdir d0\necho ok >d0/other\n"
                                  f"echo {value} >d0/file\n"
                                  + "".join(f"cp -R d{i} d{i+1}\n" for i in range(32))
                                  + f"echo {later} >d0/file\n"
                                  'holds "result" grep -q ok d32/file\n'
                                  'holds "other" grep -q ok d32/other\n')
                return ways["cases_of"](tmp)
            original = cases("ok", "later")
            for before, after, expected in (("bad", "later", ["result"]), ("ok", "new", [])):
                self.assertEqual(list(ways["uncovered_cases"](original, cases(before, after))), expected)

    def test_many_overlays_still_include_early_producers(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                script.write_text(f"echo {value} >a0/file\n"
                                  + "".join(f"cp -R a{i}/. .\n" for i in range(32))
                                  + 'holds "result" grep -q ok file\n')
                return ways["cases_of"](tmp)
            self.assertEqual(list(ways["uncovered_cases"](cases("ok"), cases("bad"))), ["result"])

    def test_replacement_after_tree_copy_only_masks_later_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                script.write_text(f"mkdir src\necho {value} >src/file\ncp -R src dst\n"
                                  "cp -R dst prior\n" + overwrite + "\ncp -R dst later\n"
                                  'holds "prior" grep -q ok prior/file\n'
                                  'holds "direct" grep -q ok dst/file\n'
                                  'holds "later" grep -q ok later/file\n')
                return ways["cases_of"](tmp)
            for overwrite in ("echo y >dst/file", "echo y >>dst/file", "false && echo y >dst/file"):
                with self.subTest(overwrite=overwrite):
                    expected = {"prior"} if overwrite == "echo y >dst/file" else {"prior", "direct", "later"}
                    self.assertEqual(set(ways["uncovered_cases"](cases("ok"), cases("bad"))), expected)

    def test_change_directory_does_not_replace_another_file(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                run = tempfile.mkdtemp(dir=tmp)
                script.write_text("mkdir dir\necho "+value+" >out\n"+enter+"\n"
                                  "echo inner >out\n"+leave+"\n"
                                  'holds "outer" grep -q ok out\n'
                                  'holds "inner" grep -q inner dir/out\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=run, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(run, "out").read_text().strip(), value)
                return ways["cases_of"](tmp)
            for enter, leave in (("cd dir", "cd .."), ("pushd dir", "popd"),
                                 ("here=dir\ncd \"$here\"", "cd -")):
                with self.subTest(enter=enter):
                    self.assertEqual(set(ways["uncovered_cases"](cases("ok"), cases("bad"))), {"outer"})

    def test_working_directory_spellings_reach_all_file_readers(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                run = tempfile.mkdtemp(dir=tmp)
                script.write_text('mkdir dir\necho ok | tee out\necho ok >other\n'
                                  + setup + '\necho '+value+' >"'+path+'"\n'+restore+'\n'
                                  'holds "result" grep -q ok out\n'
                                  'holds "other" grep -q ok other\n'
                                  'holds "again" grep -q ok out\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=run, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(run, "out").read_text().strip(), value)
                return ways["cases_of"](tmp)
            for setup, path, restore in (
                    ("", "$PWD/out", ""), ("", "${PWD}/./out", ""), ("", "$(pwd)/out", ""),
                    ("cd dir", "$OLDPWD/out", "cd .."),
                    ('here="$PWD"\ncd dir', "$here/out", "cd .."),
                    ('here="$(pwd)"\ncd dir', "$here/out", "cd .."),
                    ("cd dir", "../out", "cd ..")):
                with self.subTest(path=path, setup=setup):
                    self.assertEqual(set(ways["uncovered_cases"](cases("bad"), cases("ok"))),
                                     {"result", "again"})

    def test_literal_and_expanded_directories_do_not_hide_a_producer(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                run = tempfile.mkdtemp(dir=tmp)
                script.write_text("mkdir '$PWD' '$(pwd)'\n" + producer.replace("VALUE", value)
                                  + '\nholds "first" grep -q ok out\nholds "second" grep -q ok out\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=run, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(run, "out").read_text().strip(), value)
                return ways["cases_of"](tmp)
            for producer in ("echo VALUE >out\necho ok >other\ncp other '$PWD/out'",
                             "echo VALUE >out\necho ok >other\nmv other '$PWD/out'",
                             "echo VALUE >out\ncd '$PWD'\necho ok >out\ncd ..",
                             "echo VALUE >out\necho ok >'$PWD/out'",
                             "echo VALUE >out\necho ok >'$(pwd)/out'",
                             "echo VALUE >out\necho ok >\\$PWD/out",
                             "echo ok | tee out\necho VALUE >$(pwd)/out",
                             "echo ok | tee out\necho VALUE >`pwd`/out"):
                with self.subTest(producer=producer):
                    self.assertEqual(set(ways["uncovered_cases"](cases("bad"), cases("ok"))),
                                     {"first", "second"})

    def test_parent_components_keep_each_observation_even_through_symlinks(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                script.write_text('mkdir -p real/sub dir\nln -sfn real/sub alias\n'
                                  'echo ok >out\necho ok >real/out\necho ok >other\n'+write+
                                  'holds "result" grep -q ok '+read+'\n'
                                  'holds "other" grep -q ok other\n'
                                  'holds "again" grep -q ok '+read+'\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=tmp, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(tmp, read).read_text().strip(), "bad" if write else "ok")
                return ways["cases_of"](tmp)
            for x, y in (("dir/../out", "out"), ("alias/../out", "real/out"),
                         ("real/sub/../../out", "out")):
                for read, target in ((x, y), (y, x)):
                    for command in ("echo bad >", "echo bad | tee "):
                        with self.subTest(read=read, target=target, command=command):
                            before, after = cases(command+target+"\n"), cases("")
                            self.assertEqual(set(ways["uncovered_cases"](before, after)), {"result", "again"})

    def test_nested_links_resolve_across_components_without_touching_siblings(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                script.write_text('mkdir -p real/sub\nln -sfn real alias\nln -sfn sub real/view\n'
                                  'ln -sfn ../real real/self\necho ok >real/sub/out\necho ok >elsewhere\n'
                                  + write + 'holds "result" grep -q ok '+read+'\n'
                                  'holds "other" grep -q ok elsewhere\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=tmp, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(tmp, read).read_text().strip(), "bad" if write else "ok")
                return ways["cases_of"](tmp)
            for read, target in (("real/sub/out", "alias/view/out"), ("alias/view/out", "real/sub/out"),
                                 ("alias/self/view/out", "real/sub/out")):
                with self.subTest(read=read):
                    before, after = cases("echo bad >"+target+"\n"), cases("")
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["result"])

    def test_directory_links_share_child_writes(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                script.write_text('mkdir -p real/sub\nln -sfn real alias\nln -sfn alias second\n'
                                  'echo ok >real/sub/out\n'+write+
                                  'holds "result" grep -q ok '+read+'/sub/out\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=tmp, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(tmp, read, "sub/out").read_text().strip(), "bad" if write else "ok")
                return ways["cases_of"](tmp)
            for read, target in (("real", "alias"), ("alias", "real"), ("second", "real")):
                for command in ("echo bad >", "echo bad | tee "):
                    with self.subTest(read=read, command=command):
                        before, after = cases(command+target+"/sub/out\n"), cases("")
                        self.assertEqual(list(ways["uncovered_cases"](before, after)), ["result"])

    def test_links_share_writes_in_both_directions(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                script.write_text('rm -f out alias other\necho ok >out\n'+link+'\n'+write+
                                  'holds "result" grep -q ok '+read+'\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=tmp, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(tmp, read).read_text().strip(), "bad" if write else "ok")
                return ways["cases_of"](tmp)
            for link in ("ln out alias", "ln -s out alias", "ln out other\nln other alias",
                         "true && ln out alias", "if true; then ln out alias; fi",
                         "command ln out alias", "false || ln out alias; true"):
                for read, target in (("out", "alias"), ("alias", "out")):
                    for command in ("echo bad >", "echo bad | tee "):
                        with self.subTest(link=link, read=read, command=command):
                            before, after = cases(command+target+"\n"), cases("")
                            self.assertEqual(list(ways["uncovered_cases"](before, after)), ["result"])

    def test_pattern_writer_can_change_several_files(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text('echo ok >out\necho ok >oat\n'+command+
                                  'holds "first" grep -q ok out\nholds "second" grep -q ok oat\n')
                subprocess.run(["bash", "-c", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=tmp, timeout=5, stdout=subprocess.DEVNULL, check=True)
                bad = [label for file, label in (("out", "first"), ("oat", "second"))
                       if Path(tmp, file).read_text().strip() == "bad"]
                return ways["cases_of"](tmp), bad
            after, _ = cases("")
            for pattern in ("o[[:lower:]]t", "o[[:alpha:]]t", "o[u]t", "o?t", "o*t", "o[au]t", "./o?t", "z*", "o{u,a}t", "o{a..z}t", "o{u,{a,b}}t"):
                with self.subTest(pattern=pattern):
                    before, bad = cases("echo bad | tee "+pattern+"\n")
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), bad)

    def test_output_may_be_a_named_argument_or_a_literal_filename(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text(f'echo ok >"{path}"\n'+command+f'holds "file" grep -q ok "{path}"\n')
                return ways["cases_of"](tmp)
            for path, operation in (("out", "dd of=out"), ("out file", 'dd of="out file"'),
                                    ("result", "generate output=result"), ("out", "save --path=out"),
                                    ("of=out", "tee of=out"), ("a=b", "dd of=a=b")):
                with self.subTest(operation=operation):
                    before = cases("printf bad | "+operation+"\n")
                    self.assertEqual(list(ways["uncovered_cases"](before, cases(""))), ["file"])

    def test_end_of_options_allows_literal_output_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text(f'echo ok >"{path}"\n'+command+f'holds "file" grep -q ok -- "{path}"\n')
                return ways["cases_of"](tmp)
            for path in ("-out", "--result=file", "-file name", "--", "-x"):
                with self.subTest(path=path):
                    before = cases(f'echo bad | tee -- "{path}"\n')
                    self.assertEqual(list(ways["uncovered_cases"](before, cases(""))), ["file"])

    def test_hash_starts_a_comment_only_at_a_word_boundary(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text('echo ok >out\n'+command+'holds "file" grep -q ok out\n')
                return ways["cases_of"](tmp)
            after = cases("")
            for word in ("bad#1", "'bad#1'", r"bad\#1", '"#"', 'bad"#"1', "bad#"):
                with self.subTest(word=word):
                    before = cases("echo "+word+" | tee out\n")
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["file"])
            before = cases("echo bad # ignore | tee out\n")
            self.assertEqual(list(ways["uncovered_cases"](before, after)), [])

    def test_command_separators_are_not_output_filename_suffixes(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text('echo ok >out\n'+command+'holds "file" grep -q ok out\n')
                output = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                         "test", str(script)], cwd=tmp, timeout=5,
                                        stdout=subprocess.DEVNULL)
                return ways["cases_of"](tmp), output.returncode
            after, removed = cases("")
            self.assertEqual(removed, 0)
            for op in ("; true", "&& true", "|| true", "| cat", ">/dev/null",
                       ">>/dev/null", ">&2", ">|/dev/null"):
                with self.subTest(op=op):
                    before, original = cases("echo bad | tee out"+op+"\n")
                    self.assertEqual(original, 1)
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["file"])
            before, original = cases('echo bad | tee "out;"\n')
            self.assertEqual(original, 0)
            self.assertEqual(list(ways["uncovered_cases"](before, after)), [])

    def test_multiline_assignment_keeps_continuations(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(payload):
                script.write_text('value="ok\n'+payload+'"\nholds "value" test "$value" = "ok$nl"\n')
                output = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; nl="\n"; source "$1"',
                                         "test", str(script)], timeout=5)
                return ways["cases_of"](tmp), output.returncode
            after, removed = cases("")
            self.assertEqual(removed, 0)
            for payload in ("$(printf bad)", "bad", "one\ntwo", "  ", "# text"):
                with self.subTest(payload=payload):
                    before, original = cases(payload)
                    self.assertEqual(original, 1)
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["value"])

    def test_declaration_name_is_a_shell_input(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text('value=ok\ntarget=value\n'+command+'holds "value" test "$value" = ok\n')
                output = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                         "test", str(script)], timeout=5)
                return ways["cases_of"](tmp), output.returncode
            after, removed = cases("")
            self.assertEqual(removed, 0)
            for name in ("declare", "export", "typeset", "readonly"):
                for key in ("$target", "val${target#val}", "$(printf value)"):
                    with self.subTest(name=name, key=key):
                        before, original = cases(f'{name} "{key}=$(printf bad)"\n')
                        self.assertEqual(original, 1)
                        self.assertEqual(list(ways["uncovered_cases"](before, after)), ["value"])

    def test_command_environment_does_not_replace_shell_value(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text('value=ok\n'+command+statement+'\nholds "value" test "$value" = ok\n')
                output = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                         "test", str(script)], timeout=5)
                return ways["cases_of"](tmp), output.returncode
            for statement in ("value=ok true", "value=ok other=1 true",
                              'value="two words" true', "value=ok | cat",
                              "(\nvalue=ok\n)", "(\n(\nvalue=ok\n)\n)",
                              "(\n{\nvalue=ok\n}\n)",
                              'echo "$(\nvalue=ok\n)" >/dev/null',
                              "{\nvalue=ok\n} | cat", "echo x | {\nvalue=ok\n}"):
                with self.subTest(statement=statement):
                    before, original = cases("value=$(printf bad)\n")
                    after, removed = cases("")
                    self.assertEqual((original, removed), (1, 0))
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["value"])
            statement = 'value="ok"'
            before, original = cases("value=bad\n")
            after, removed = cases("")
            self.assertEqual((original, removed), (0, 0))
            self.assertEqual(list(ways["uncovered_cases"](before, after)), [])

    def test_loop_transfer_preserves_variable_inputs(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text('value=ok\n'+command+'for key in a b; do\n  '+skip+
                                  '\n  value=ok\ndone\nholds "value" test "$value" = ok\n')
                output = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; '
                                         'probe() { echo bad; }; source "$1"', "test", str(script)],
                                        timeout=5)
                return ways["cases_of"](tmp), output.returncode
            for skip in ("break", "continue", "if true; then continue; fi"):
                before, original = cases("value=$(probe)\n")
                after, removed = cases("")
                self.assertEqual((original, removed), (1, 0))
                self.assertEqual(list(ways["uncovered_cases"](before, after)), ["value"])

    def test_literal_loop_may_skip_a_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text('echo ok >out\n'+command+'for key in a b; do\n  '+skip+
                                  '\n  '+write+'\ndone\nsays "file" ok out\n')
                return ways["cases_of"](tmp)
            for skip in ("break", "continue", "if true; then continue; fi"):
                for write in ("echo ok >out", "cp sample out"):
                    with self.subTest(skip=skip, write=write):
                        self.assertEqual(list(ways["uncovered_cases"](
                            cases("run_project >out\n"), cases(""))), ["file"])

            skip = ":"
            write = "run_project >out"
            before = cases("")
            skip = "continue"
            self.assertEqual(list(ways["uncovered_cases"](before, cases(""))), ["file"])

    def test_skipped_redirection_preserves_prior_producers(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(command):
                script.write_text('echo ok >out\n'+command+overwrite+'\nholds "file" grep ok out\n')
                return ways["cases_of"](tmp)
            for overwrite in ("if false; then echo unused >out; fi",
                              "while false; do echo unused >out; done",
                              "case no in yes) echo unused >out;; esac",
                              "echo 'unused >out'"):
                with self.subTest(overwrite=overwrite):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases("run_project >out\n"), cases(""))), ["file"])

    def test_loop_guards_control_later_file_observations(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(header):
                script.write_text('echo good >log\n'+header+'\n  echo bad >log\n  break\ndone\n'
                                  'holds "file" grep good log\nholds "other" true\n')
                return ways["cases_of"](tmp)
            for loop in ("while", "until"):
                for separator in ("; ", "\n"):
                    pattern = loop+" %s"+separator+"do"
                    with self.subTest(loop=loop, separator=separator):
                        self.assertEqual(list(ways["uncovered_cases"](
                            cases(pattern % "true"), cases(pattern % "false"))), ["file"])

    def test_compound_status_requires_its_producers(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                code = subprocess.run(["bash", "-p"], input=text, text=True, timeout=5).returncode
                script.write_text(text+'holds "status" test "$?" = 0\nholds "other" true\n')
                return code, ways["cases_of"](tmp)
            for block in ("{\n%s}\n", "(\n%s)\n", "(\n{\n%s}\n)\n",
                          "if true; then\n%selse\ntrue\nfi\n", "for i in a; do\n%sdone\n",
                          "case ok in\nok)\n%s;;\nesac\n"):
                with self.subTest(block=block):
                    failure, before = cases(block % "true\nfalse\n")
                    success, after = cases(block % "true\n")
                    self.assertEqual((failure, success), (1, 0))
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["status"])

    def test_multiline_status_keeps_all_pipeline_stages(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(pipeline):
                script.write_text('set -o pipefail\n'+pipeline+'true\nholds "status" test "$?" = 0\n')
                return ways["cases_of"](tmp)
            for before in ("false |\n", "false | # comment\n\n# note\n", "false |\n true |\n",
                           "false &&\n", "false && # comment\n"):
                self.assertEqual(list(ways["uncovered_cases"](cases(before), cases(""))), ["status"])

    def test_last_argument_needs_the_previous_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for read in ('$_', '${_}', '${_:-default}'):
                after = f'holds "fresh" test "{read}" = ok\n'
                base = ': ok\n'
                other = ': bad\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(base + other + after), cases(base + after))), ["fresh"])
                self.assertEqual(cases(other + base + after), cases(base + after))

    def test_pipeline_status_requires_the_observed_pipeline(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for read in ('${PIPESTATUS[0]}', '${PIPESTATUS[@]}', '$PIPESTATUS', '$?'):
                after = f'holds "fresh" test "{read}" = 0\n'
                base = 'true\n'
                pipeline = 'false | true\n'
                self.assertEqual(list(ways["uncovered_cases"](
                    cases(base + pipeline + after), cases(base + after))), ["fresh"])
                self.assertEqual(cases(pipeline + base + after), cases(base + after))

    def test_shell_output_variables_require_their_producer(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            # Dynamic code can also exit the shell. Its disappearance must
            # be reported in addition to the loss of the variable producer.
            indirect = {'eval "value=bad"': "value=bad", "source setup.sh": "source setup.sh",
                        ". setup.sh": ". setup.sh"}
            for write in ('printf -v value %s "$(probe)"', 'read -r value <result',
                          'case x in x) value=$(probe) ;; esac',
                          'case x in z|x)read value <log;; esac',
                          'case x in (x)printf -v value %s bad;; esac',
                          'eval "value=bad"', 'source setup.sh', '. setup.sh',
                          'printf abc%n value', 'printf -- "%s%n" text value',
                          'printf -v buf %n value', 'fmt=%n; printf "$fmt" value',
                          'declare -n ref=value; ref=bad', 'typeset -n ref=value\nref=bad',
                          'printf -v "value" %s new', 'read first value <result',
                          'printf -vvalue %s bad', 'printf -v"value" %s bad',
                          'builtin printf -vvalue %s bad', 'command printf -v value %s bad',
                          'printf -v value %s printf', 'LC_ALL=C printf -vvalue %s bad',
                          'read -r value<result', 'read value<<<bad', 'read -r value; true',
                          '< /dev/stdin read value', '0<result read -r value',
                          '2>err <result builtin read value', '<<<bad read value',
                          'true && LC_ALL=C <result read value', '>log printf -v value %s bad',
                          'time printf -v value %s bad', 'time -p -- read value <result',
                          'true && time ! builtin printf -vvalue %s bad',
                          'if true; then time -p command read value; fi'):
                with self.subTest(write=write):
                    before = 'value=ok\n'
                    after = 'holds "fresh" test "$value" = ok\n'
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(before + write + "\n" + after), cases(before + after))),
                        [indirect[write], "fresh"] if write in indirect else ["fresh"])

    def test_unknown_output_cannot_reuse_a_previous_observation(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for setup in ("printf -v log out", "read log <name", "log=$(choose_path)", "get_path log"):
                for write in ('run_project >"$log"', 'run_project | tee "$log"', 'cp source "$log"'):
                    with self.subTest(setup=setup, write=write):
                        first = setup + '\necho ok >out\nsays "first" ok out\n'
                        rest = 'holds "unrelated" true\nsays "second" ok out\n'
                        self.assertEqual(list(ways["uncovered_cases"](
                            cases(first + write + "\n" + rest), cases(first + rest))), ["second"])

    def test_rejected_redirect_keeps_previous_file_contents(self):
        import os, subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(with_write):
                with tempfile.TemporaryDirectory(dir=tmp) as cwd:
                    seed = 'echo bad >out\n' if with_write else ''
                    script.write_text(seed + protect + '\necho ok >|out\nholds "reader" grep -qx ok out\n')
                    actual = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                             "test", str(script)], cwd=cwd, timeout=5, capture_output=True)
                    if os.geteuid() != 0:
                        self.assertEqual(actual.returncode, int(bool(protect) and "unrelated" not in protect and with_write), actual.stderr)
                    return ways["cases_of"](tmp)
            for protect in ('chmod 444 out', 'chmod a-w ./out', 'true && chmod u-w out',
                            'f=out\nchmod 444 "$f"', 'deny() { chmod 444 out; }\ndeny',
                            'ln out alt\nchmod 444 alt', 'chmod 444 unrelated', ''):
                with self.subTest(protect=protect):
                    expected = ["reader"] if protect and "unrelated" not in protect else []
                    self.assertEqual(list(ways["uncovered_cases"](cases(True), cases(False))), expected)

    def test_globs_reach_literal_writes_in_guards_and_readers(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                with tempfile.TemporaryDirectory(dir=tmp) as cwd:
                    script.write_text('echo ok >out\n' + write + '\n' + read + '\n')
                    result = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                             "test", str(script)], cwd=cwd, timeout=5, capture_output=True)
                    self.assertEqual(result.returncode, int(write.endswith(">out")), result.stderr)
                    return ways["cases_of"](tmp)
            for pattern in ('o?t', './o*', 'o[uv]t', 'o[!v]t', 'o[[:lower:]]t', 'o[[:alnum:]]t',
                            'o[^v]t', 'o[[:alpha:]0-9]t', 'o[a[:lower:]]t'):
                for read in ('if grep -qx ok '+pattern+'; then\nholds "reader" true\nelse\nfalse\nfi',
                             'holds "reader" grep -qx ok '+pattern,
                             'cp '+pattern+' copy\nholds "reader" grep -qx ok copy'):
                    with self.subTest(read=read):
                        after = cases("")
                        # The else branch returns false to Bash independently of the reader.
                        expected = ["reader"]
                        if read.startswith("if "):
                            expected.append("exit status of final if")
                        self.assertEqual(list(ways["uncovered_cases"](cases("echo bad >out"), after)), expected)
                        self.assertEqual(list(ways["uncovered_cases"](cases("echo bad >xyz"), after)), [])

    def test_unresolved_readers_retain_literal_producers(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                with tempfile.TemporaryDirectory(dir=tmp) as cwd:
                    script.write_text('read log <<<artifact.log\necho ok >artifact.log\n' + write +
                                      '\n' + read + '\n')
                    result = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                             "test", str(script)], cwd=cwd, timeout=5, capture_output=True)
                    self.assertEqual(result.returncode, int(bool(write)), result.stderr)
                    return ways["cases_of"](tmp)
            for read in ('holds "reader" grep -qx ok "$log"',
                         'cp "$log" copy\nholds "reader" grep -qx ok copy',
                         'holds "reader" test "$(cat "$log")" = ok',
                         'inspect() { grep -qx ok "$log"; }\nholds "reader" inspect',
                         'holds "reader" grep -qx ok "$log"\nholds "again" grep -qx ok "$log"'):
                with self.subTest(read=read):
                    expected = {"reader", "again"} if "again" in read else {"reader"}
                    self.assertEqual(set(ways["uncovered_cases"](cases("echo bad >artifact.log"),
                                                                 cases(""))), expected)

    def test_indirect_writes_reach_shell_file_predicates(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(write):
                with tempfile.TemporaryDirectory(dir=tmp) as cwd:
                    script.write_text('read log <<<out\nop=-s\n' + write +
                                      '\nholds "reader" ' + predicate + '\n')
                    actual = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                             "test", str(script)], cwd=cwd, timeout=5, capture_output=True)
                    self.assertEqual(actual.returncode, int(bool(write)), actual.stderr)
                    return ways["cases_of"](tmp)
            for predicate in ('test ! -s out', '[ ! -f out ]', 'test ! -e out',
                              'test ! out -ef out', 'test ! "$op" out', 'test ! -r out',
                              'test ! -s ./out', '[ ! -s out -a -n yes ]'):
                with self.subTest(predicate=predicate):
                    before = cases('echo bad >"$log"')
                    self.assertEqual(list(ways["uncovered_cases"](before, cases(""))), ["reader"])
            def helper(write):
                script.write_text('read log <<<out\n' + write + '\ninspect() { test -s out; }\n'
                                  'holds "reader" inspect\nholds "gap" true\n')
                return ways["cases_of"](tmp)
            self.assertEqual(list(ways["uncovered_cases"](helper('echo bad >"$log"'), helper(""))),
                             ["reader"])
            def inventory(write):
                script.write_text('read log <<<out\n' + write + '\nholds "scalar" test -n yes\n')
                return ways["cases_of"](tmp)
            self.assertEqual(list(ways["uncovered_cases"](inventory('echo bad >"$log"'), inventory(""))), [])

    def test_indirect_file_writes_survive_all_reads_and_copying(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                run = tempfile.mkdtemp(dir=tmp)
                script.write_text(seed + '\nprintf -v log out\n' + write.replace("VALUE", value)
                                  + '\nholds "gap" true\nholds "first" grep -q ok out\n'
                                  'cp out copy\nholds "copy" grep -q ok copy\n'
                                  'holds "repeat" grep -q ok out\n')
                subprocess.run(["bash", "-ec", 'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=run, timeout=5, stdout=subprocess.DEVNULL, check=True)
                self.assertEqual(Path(run, "copy").read_text().strip(), value)
                return ways["cases_of"](tmp)
            for seed in ("echo ok | tee out", "echo ok >out"):
                for write in ('echo VALUE >"$log"', 'echo VALUE | tee "$log"',
                              'echo VALUE >src\ncp src "$log"'):
                    with self.subTest(seed=seed, write=write):
                        self.assertEqual(set(ways["uncovered_cases"](cases("bad"), cases("ok"))),
                                         {"first", "copy", "repeat"})

    def test_only_effective_redirections_replace_file_producers(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(with_probe):
                run = tempfile.mkdtemp(dir=tmp)
                script.write_text(("echo bad >out\n" if with_probe else "") + mode + "\n"
                                  + replacement + '\nholds "result" grep -q ok out\n')
                subprocess.run(["bash", "-c",
                                'holds() { :; }; source "$1"', "test", str(script)],
                               cwd=run, timeout=5, capture_output=True, check=True)
                self.assertEqual(Path(run, "out").read_text().strip(),
                                 "bad" if survives and with_probe else "ok")
                return ways["cases_of"](tmp)
            for mode, replacement, survives in (
                    ("set -C", "echo ok >out", True),
                    ("set -o noclobber", "echo ok >out", True),
                    ("set -uC", "echo ok >out", True),
                    ("set -C\nset +C\nshopt -so noclobber", "echo ok >out", True),
                    ("shopt -s -o noclobber", "echo ok >out", True),
                    ("shopt -os noclobber", "echo ok >out", True),
                    ("shopt -so noclobber\nshopt -uo noclobber", "echo ok >out", False),
                    ("set -C\ntrue && set +C", "echo ok >out", False),
                    ("set -C\nfalse && set +C", "echo ok >out", True),
                    ("enable_guard() { set -C; }\nenable_guard", "echo ok >out", True),
                    ("flag=-C\nset \"$flag\"", "echo ok >out", True),
                    ("set -C", "echo ok >|out", False),
                    ("set -C\nset +C", "echo ok >out", False),
                    ("set -o noclobber\nset +o noclobber", "echo ok >out", False),
                    ("set -u", "echo ok >out", False)):
                with self.subTest(mode=mode, replacement=replacement):
                    missing = list(ways["uncovered_cases"](cases(True), cases(False)))
                    if survives or "&&" not in mode:
                        self.assertEqual(missing, ["result"] if survives else [])

    def test_failed_command_cannot_erase_the_last_successful_write(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                run = tempfile.mkdtemp(dir=tmp)
                script.write_text(seed.replace("VALUE", value) + "\n" + attempt +
                                  '\nholds "result" grep -q ok out\n')
                result = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                         "test", str(script)], cwd=run, timeout=5, capture_output=True)
                self.assertEqual(result.returncode, int(value != "ok"))
                return ways["cases_of"](tmp)
            for seed in ("echo VALUE >out", "echo VALUE | tee out"):
                for attempt in ("cp missing out", "mv missing out", "echo ok <missing >out",
                                "echo ok 2>missing/log >out"):
                    with self.subTest(seed=seed, attempt=attempt):
                        self.assertEqual(list(ways["uncovered_cases"](cases("bad"), cases("ok"))),
                                         ["result"])

    def test_a_later_failed_redirect_does_not_restore_truncated_output(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                run = tempfile.mkdtemp(dir=tmp)
                script.write_text("echo " + value + " >out\necho ok >out 2>missing/log\n"
                                  'holds "result" test ! -s out\n')
                subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"',
                                "test", str(script)], cwd=run, timeout=5, capture_output=True, check=True)
                self.assertEqual(Path(run, "out").read_bytes(), b"")
                return ways["cases_of"](tmp)
            self.assertEqual(list(ways["uncovered_cases"](cases("bad"), cases("ok"))), [])

    def test_rejected_assignment_keeps_value_and_declaration(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value, declaration):
                seed = f"value=$(printf {value})" if value else ""
                script.write_text('value=ok\n' + seed + '\n'
                                  + declaration + '\nvalue=ok\nholds "reader" test "$value" = ok\n')
                actual = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }; source "$1"', "test", str(script)],
                                        timeout=5, capture_output=True)
                self.assertEqual(actual.returncode, int(bool(declaration) and bool(value)))
                return ways["cases_of"](tmp)
            for declaration in ("readonly value", "declare -r value", "typeset -rx value",
                                "protect() { readonly value; }\nprotect",
                                "name=value\nreadonly \"$name\"", "true && readonly value"):
                with self.subTest(declaration=declaration):
                    before = cases("bad", declaration)
                    for after in (cases("", declaration), cases("bad", "")):
                        self.assertEqual(list(ways["uncovered_cases"](before, after)), ["reader"])
            self.assertEqual(list(ways["uncovered_cases"](cases("bad", ""), cases("", ""))), [])

    def test_external_writers_are_not_assumed_to_be_read_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for write in ("run | tee out", "save --output=out", "mytool -q ./out"):
                first = write + '\nsays "first" ok out\n'
                second = 'says "second" ok out\n'
                for gap in ("", 'holds "unrelated" true\n'):
                    before = cases(first + write + "\n" + gap + second)
                    after = cases(first + gap + second)
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["second"])

    def test_unused_helper_does_not_overwrite_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                script.write_text(f'v={value}\nunused() {{\n v=b\n}}\n'
                                  'reads() { test "$v" = a; }\nholds "A" reads\nholds "B" test "$v" = a\n')
                return ways["cases_of"](tmp)
            self.assertEqual(list(ways["uncovered_cases"](cases("a"), cases("x"))), ["A", "B"])

    def test_log_cannot_be_reused_instead_of_repeating_the_action(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            source = """collect() { run_project >"$WORK/session.log" 2>&1; }
produce() { collect; }
produce
says "first" "warn" "$WORK/session.log"
produce
holds "unrelated" true
says "again" "warn" "$WORK/session.log"
"""
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            before = cases(source)
            for substitute in ("", "if false; then\nproduce\nfi\n", "produce --other\n"):
                after = cases(source.replace("produce\nholds", substitute + "holds"))
                self.assertEqual(list(ways["uncovered_cases"](before, after)), ["again"])
            after = cases(source.replace("run_project", "true"))
            self.assertEqual(list(ways["uncovered_cases"](before, after)), ["first", "again"])

    def test_observations_survive_intervening_checks_and_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            source = """waits_in() { grep -q waiting "$1"; }
observed=no
waits_in log && observed=yes
saved="$observed"
release
check "released" 0 "$?"
holds "saw contention" test "$saved" = yes
holds "independent" true
"""
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            before = cases(source)
            for original, replacement in [('waits_in log && ', ''), ('grep -q waiting "$1"', 'true'),
                                          ('observed=no', 'observed=yes'), ('saved="$observed"', 'saved=yes')]:
                with self.subTest(original=original):
                    after = cases(source.replace(original, replacement))
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), ["saw contention"])
            self.assertEqual(list(ways["uncovered_cases"](
                before, cases(source.replace("release\n", "true\n")))), ["released"])

    def test_helper_exit_is_local_only_after_its_own_command(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(label, first):
                script.write_text('review() {\n  ' + first + '\n  check "$1" 0 "$?"\n}\n'
                                  'check "' + label + '" 0 "$?"\nreview "after" 0 "ok"\n')
                return ways["cases_of"](tmp)["after"]
            self.assertEqual(cases("one", "local title=$1"), cases("two", "local title=$1"))
            self.assertNotEqual(cases("one", "local code=$?"), cases("two", "local code=$?"))

    def test_conditional_observations_keep_the_guard(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(test):
                script.write_text('seen=no\nif ' + test + '; then\n  seen=yes\nfi\n'
                                  'holds "observed" test "$seen" = yes\n'
                                  'seen=no\nholds "later" test "$seen" = no\n')
                return ways["cases_of"](tmp)
            self.assertEqual(list(ways["lost_cases"](cases("observe"), cases("true"))), ["observed"])

    def test_loop_configuration_is_part_of_the_obligation(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value):
                script.write_text('for n in none 0 05; do\n  printf "%s" "' + value +
                                  '" >config\n  check "trial" 0\ndone\n')
                return ways["cases_of"](tmp)
            before, after = cases("$n"), cases("0")
            self.assertEqual(list(ways["lost_cases"](before, after)), ["trial", "exit status of final loop"])
            self.assertEqual(list(ways["uncovered_cases"](before, after)), ["trial", "exit status of final loop"])

    def test_quoted_predicate_is_not_a_display_label(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(helper, expected):
                script.write_text(helper+'() {\n  if test "$1" = "$2"; then\n'
                                  '    assertion_passed "match"\n  fi\n}\n'
                                  +helper+' "'+expected+'" actual\n')
                return ways["cases_of"](tmp)
            for helper in ("on_the_way", "compare_result"):
                before = cases(helper, "3")
                self.assertTrue(before)
                self.assertEqual(list(ways["uncovered_cases"](before, cases(helper, "0"))), ["3"])

    def test_predicate_can_read_the_callers_label(self):
        import subprocess
        source = (CHECK.parents[1] / "templates/review/lib/selftest.sh").read_text()
        helpers = "".join(source[source.index(name + "() {"):].split("\n}", 1)[0] + "\n}\n"
                          for name in ("assertion_passed", "holds"))
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(label, expected):
                script.write_text(helpers + 'FAILURES=0\nprobe() {\n  test "$name" = ok\n}\n'
                                  + f'holds "{label}" probe\nexit "$FAILURES"\n')
                actual = subprocess.run(["bash", str(script)], env=dict(os.environ, WORK=work),
                                        capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, expected, actual.stderr)
                return ways["cases_of"](work)
            before, after = cases("bad", 1), cases("ok", 0)
            self.assertIn("bad", ways["uncovered_cases"](before, after))

    def test_defined_commands_may_consume_argument_one(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value, expected):
                script.write_text(name + '() { test "$1" = good; }\n' + name + ' "' + value + '"\n')
                self.assertEqual(subprocess.run(["bash", str(script)], timeout=5).returncode, expected)
                return ways["cases_of"](work)
            for name in ("check", "assertion_passed", "holds", "says", "never_says"):
                with self.subTest(name=name):
                    self.assertIn("bad", ways["uncovered_cases"](cases("bad", 1), cases("good", 0)))

    def test_status_and_scope_cannot_hide_a_failure(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, code):
                script.write_text(text + "\n")
                run = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(run.returncode, code, run.stderr)
                return ways["cases_of"](work)
            for finish in ("exit", 'exit "$?"'):
                failed = cases("false\n" + finish, 1)
                for definition in ("f() { :; }", "f() {\n  false\n}"):
                    with self.subTest(finish=finish, definition=definition):
                        masked = cases("false\n" + definition + "\n" + finish, 0)
                        self.assertTrue(list(ways["uncovered_cases"](failed, masked)))
            check = "false || exit 1"
            failed = cases(check + "\ntrue", 1)
            for opening, closing in (("{", "}"), ("(", ")"), ("{\n{", "}\n}")):
                with self.subTest(opening=opening):
                    group = opening + "\n" + check + "\n" + closing
                    masked = cases(group + " <" + work + "/missing\ntrue", 0)
                    self.assertTrue(list(ways["uncovered_cases"](failed, masked)))
                    if opening != "(":
                        plain = cases(group + "\ntrue", 1)
                        self.assertTrue(list(ways["uncovered_cases"](plain, masked)))

            for opening, closing in (("{", "}"), ("{\n{", "}\n}"), ("(", ") || exit 1"),
                                     ("if true; then", "fi"), ("for x in a; do", "done"),
                                     ("case a in\na)", ";;\nesac")):
                group = opening + "\n" + check + "\n" + closing + "\ntrue"
                plain = cases(group, 1)
                guard = "true ||" if opening == "(" else "false &&"
                for prefix in ("true ||", guard + " # guard\n# continuation", "true ||\ntrue ||"):
                    with self.subTest(group=opening, prefix=prefix):
                        masked = cases(prefix + "\n" + group, 0)
                        self.assertTrue(list(ways["uncovered_cases"](plain, masked)))
                same = cases("# true ||\n" + group, 1)
                self.assertFalse(list(ways["uncovered_cases"](plain, same)))

    def test_control_operators_survive_trailing_comments(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, code):
                raw = 'holds() { shift; "$@"; }\n' + text
                script.write_text(raw)
                run = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(run.returncode, code, run.stderr)
                return ways["cases_of"](work)
            for check in ('test 1 = 2 || exit 1', 'holds "case" false || exit 1'):
                failed = cases(check + '\ntrue\n', 1)
                for prefix in ('true || # skip', 'true || # skip\n\n# another',
                               'true && true || # skip', 'true || # first\nfalse || # second'):
                    with self.subTest(check=check, prefix=prefix):
                        masked = cases(prefix + '\n' + check + '\ntrue\n', 0)
                        self.assertTrue(list(ways["uncovered_cases"](failed, masked)))
                for prefix in ('echo "||" # output', 'true # not an operator ||', r'echo \|'):
                    with self.subTest(prefix=prefix):
                        same = cases(prefix + '\n' + check + '\ntrue\n', 1)
                        self.assertFalse(list(ways["uncovered_cases"](failed, same)))

    def test_shell_line_boundaries_are_only_line_feeds(self):
        import subprocess
        from test_selftest_schedule import runner
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            helper = b'holds() {\n  shift\n  "$@"\n}\n'
            memo = {}
            def cases(text, code):
                raw = helper + text
                script.write_bytes(raw)
                run = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(run.returncode, code)
                result = ways["cases_of"](work, memo)
                runner["bind_iterations"](script)
                self.assertEqual(script.read_bytes(), raw)
                return result
            for separator in (b"\r", b"\v", b"\f", "\u2028".encode()):
                with self.subTest(separator=separator):
                    check = b'holds "trial" false\n'
                    failed = cases(b"# header\n" + check, 1)
                    masked = cases(b"# header" + separator + check, 0)
                    self.assertTrue(list(ways["uncovered_cases"](failed, masked)))
                    failed = cases(b'holds "trial" test "a' + separator + b'\nb" = "a\nb"\n', 1)
                    normal = cases(b'holds "trial" test "a\nb" = "a\nb"\n', 0)
                    self.assertTrue(list(ways["uncovered_cases"](failed, normal)))

    def test_conditional_helpers_keep_inputs(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(setup, guard):
                script.write_text('probe() { test "$x" = good; }\n'
                                  'wrapper() { probe; }\nx=good\n' + setup +
                                  'if ' + guard + '; then\n  true\nelse\n  exit 1\nfi\ntrue\n')
                run = subprocess.run(["bash", str(script)], timeout=5)
                self.assertEqual(run.returncode, int('bad' in setup))
                return ways["cases_of"](work)
            for guard in ("probe", "wrapper", "true && wrapper"):
                with self.subTest(guard=guard):
                    after = cases("", guard)
                    self.assertTrue(list(ways["uncovered_cases"](cases("x=bad\n", guard), after)))
                    self.assertFalse(list(ways["lost_cases"](cases("y=other\n", guard), after)))

    def test_final_assertion_can_control_shell_success(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(tail, expected):
                script.write_text('holds() { shift; "$@"; }\n' + tail)
                result = subprocess.run(["bash", str(script)], timeout=5)
                self.assertEqual(result.returncode, expected)
                return ways["cases_of"](work)
            for label in ('first', '"first"'):
                line = 'holds ' + label + ' false\n'
                with self.subTest(label=label):
                    failed = cases(line, 1)
                    masked = cases(line + 'true\n', 0)
                    self.assertTrue(list(ways["uncovered_cases"](failed, masked)))
                    self.assertEqual(list(ways["lost_cases"](masked, failed)), [])
                    self.assertEqual(list(ways["lost_cases"](failed, cases(line + '# end\n', 1))), [])
                    for definition in ("unused() { :; }\n", "unused() {\n  false\n}\n"):
                        after = cases(line + definition, 0)
                        self.assertTrue(list(ways["uncovered_cases"](failed, after)))
                        self.assertFalse(list(ways["lost_cases"](after, failed)))
                    swapped = cases(line + 'holds "other" true\n', 0)
                    self.assertTrue(list(ways["uncovered_cases"](failed, swapped)))

    def test_compound_final_status_after_a_check(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(tail, expected):
                script.write_text('holds() { shift; "$@"; }\n' + line + '\n' + tail)
                self.assertEqual(subprocess.run(["bash", str(script)], timeout=5).returncode, expected)
                return ways["cases_of"](work)
            for join in ("; ", " && ", " | "):
                line = 'holds "first" true' + join + 'test 1 = 2'
                with self.subTest(join=join):
                    self.assertTrue(list(ways["uncovered_cases"](cases("", 1), cases("true\n", 0))))

    def test_preserve_failures_in_multiline_helpers_and_exit_arguments(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, succeeds, *, command=False):
                script.write_text(text)
                args = ["-c", text] if command else [str(script)]
                run = subprocess.run(["bash", *args], capture_output=True, timeout=5)
                self.assertEqual(run.returncode == 0, succeeds, run.stderr)
                return ways["cases_of"](work)
            for verb in ("exit", "builtin exit", "command exit"):
                failed = "test 1 = 2 || " + verb + " 0 1\ntrue\n"
                with self.subTest(verb=verb):
                    # Bash 3 can continue on the next line of a file after
                    # this diagnostic. The same text with -c exits nonzero.
                    before = cases(failed, False, command=True)
                    after = cases("true\n", True, command=True)
                    self.assertTrue(list(ways["uncovered_cases"](before, after)))
            for opening in ("probe() { ", "probe() {\n  "):
                for value in ("a  \nb", "a\nb  \nc"):
                    clean = value.replace("  ", "")
                    failed = (opening + 'test "' + value + '" = "' + clean +
                              '" || exit 1\n}\nprobe\ntrue\n')
                    with self.subTest(opening=opening, value=value):
                        self.assertTrue(list(ways["uncovered_cases"](
                            cases(failed, False), cases(failed.replace(value, clean), True))))

    def test_condition_keeps_multiline_shell_data(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(value, expected):
                script.write_text('if test ' + quote + value + quote +
                                  ' = "a\nb"; then\n  echo "ok    exact"\nelse\n  exit 1\nfi\n')
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, expected, actual.stderr)
                return ways["cases_of"](work)
            for quote in ("'", '"'):
                for value in ("a  \nb", "a\n  b", "a\n \nb"):
                    with self.subTest(quote=quote, value=value):
                        self.assertTrue(list(ways["uncovered_cases"](
                            cases(value, 1), cases("a\nb", 0))))

    def test_guarded_rename_keeps_the_predicate(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(label, condition):
                script.write_text(f'if {condition}; then\n  assertion_passed "{label}"\nfi\n')
                return ways["cases_of"](tmp)
            before = cases("Old", "test -e file")
            self.assertEqual(list(ways["uncovered_cases"](before, cases("New", "test -e file"))), [])
            self.assertEqual(list(ways["uncovered_cases"](before, cases("New", "true"))), ["Old"])

    def test_explanation_does_not_replace_a_missing_execution(self):
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        before = {"first": {'check "first" 0': 1}, "second": {'check "second" 0': 1}}
        for after in ({"first": before["first"]},
                      {"first": before["first"], "other": {'check "other" 1': 1}}):
            with self.subTest(after=after), patch.dict(
                    gate.__globals__, cases_of=lambda path, memo: before if isinstance(path, str) else after,
                    try_all=lambda *_: [], prove=lambda *_: []):
                failures = gate(Path(root), "second — covered under another name")
                self.assertTrue(any("second" in text for text in failures))

    def test_defined_check_rename_is_not_an_output_only_change(self):
        source = (CHECK.parents[1] / "templates/review/lib/selftest.sh").read_text()
        start = source.index("assertion_passed() {")
        end = source.index("\n}\n", source.index("check() {", start))
        case = "outside a git repository /qa is held back, not let through"
        call = source.index('check "' + case + '"')
        real = source[start:end+3] + source[call:].split("\n", 2)[0] + "\n" + source[call:].split("\n", 2)[1] + "\n"
        with tempfile.TemporaryDirectory() as work:
            test = Path(work, "templates/review/lib/selftest.sh")
            test.parent.mkdir(parents=True)
            test.write_text(real)
            before = ways["cases_of"](work)
            test.write_text(real.replace(case, "renamed case", 1))
            self.assertIn(case, ways["uncovered_cases"](before, ways["cases_of"](work)))

    def test_report_checked_before_work_even_after_a_pass(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            cache, progress, root = (Path(tmp, name) for name in ("cache", "progress", "tree"))
            cache.mkdir()
            # A concurrent edit of the real checker must not turn a report
            # test into a full run of both versions.
            baseline = Path(tmp, "baseline")
            copytree(CHECK.parents[1], baseline, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            copytree(baseline, root, symlinks=True)
            test = root / "templates/review/lib/selftest.sh"
            # Exercise the report cache with a pure display rename. A
            # locally defined shell function can consume its label as data.
            case = "readable output"
            display = 'if test -r README.md; then\n  echo "ok    readable output"\nfi\n'
            (baseline / "templates/review/lib/selftest.sh").write_text(display)
            test.write_text(display)
            self.assertIn(case, ways["cases_of"](root))
            test.write_text(test.read_text().replace(case, "renamed case", 1))
            reason = case + " — covered under another name"
            calls = []
            def run(tree, only, quick, progress, history):
                def execute():
                    calls.append("run")
                    return []
                return ways["checked"](progress, "base checker", "fixture", execute, [])
            with patch.dict(gate.__globals__, HERE=str(baseline / "tools"), try_all=run,
                            prove=lambda *_: [], run_candidate=lambda *a, **k: self.fail("unexpected checker replay")):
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

    def test_reuse_only_the_verified_baseline_fault_batch(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            cache, work = Path(tmp, "cache"), Path(tmp, "progress")
            cache.mkdir()
            base, candidate = Path(tmp, "base"), Path(tmp, "candidate")
            copytree(CHECK.parents[1], base, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            (base / "templates/review/lib/selftest.sh").write_text(
                'if test -r update.sh; then\n  echo "ok    updater is readable"\nfi\n')
            copytree(base, candidate, symlinks=True)
            calls = []
            def probe(source, batch, *_):
                calls.append((Path(source), set(batch)))
                return []
            def check(marker, expected):
                (candidate / "README.md").write_text(marker)
                calls.clear()
                self.assertFalse(gate(str(candidate), "", work, cache))
                self.assertEqual([root for root, _ in calls], expected)
            with patch.dict(gate.__globals__, HERE=str(base / "tools"), try_all=lambda *_: [],
                            run_candidate=lambda *a, **k: 0, prove=probe):
                check("first", [base, candidate])
                first_batch = calls[0][1]
                staged = work / "base-faults"
                key = staged.read_text()
                def concurrent(directory, batch, progress, verify_candidate, published):
                    self.assertEqual(batch, key)
                    verify_candidate()
                    self.assertFalse(published())
                    if finish:
                        staged.replace(cache / key)
                        self.assertTrue(published())
                    return True

                workers = dict(ways["check_workers"](), run_during_base_check=concurrent)
                with patch.dict(gate.__globals__, check_workers=lambda: workers):
                    finish = False
                    check("owner interrupted", [candidate, base])
                    finish = True
                    check("owner published", [candidate])
                check("second", [candidate])
                updater = candidate / "update.sh"
                original = updater.read_bytes()
                updater.write_bytes(original + b"\n# revised updater\n")
                check("larger batch", [base, candidate])
                self.assertTrue(calls[0][1] > first_batch)
                updater.write_bytes(original)
                (cache / key).write_text("partial")
                check("third", [base, candidate])
                (cache / key).write_text(key)
                staged.unlink(missing_ok=True)
                checker = candidate / "tools/whole-way.py"
                original_checker = checker.read_bytes()
                checker.write_bytes(original_checker + b"\n# another reader may load files outside tools\n")
                check("different checker", [base, candidate])
                self.assertFalse(staged.exists())
                checker.write_bytes(original_checker)
                helper = candidate / "tools/stand-ins/gh"
                helper.rename(candidate / "helper")
                helper.symlink_to("../../helper")
                check("linked reader", [base, candidate])
                self.assertFalse(staged.exists())
                helper.unlink()
                (candidate / "helper").rename(helper)
                (base / "README.md").write_text("changed base")
                check("fourth", [base, candidate])

    def test_update_dependency_requires_previous_probe_until_verified(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp, "cache")
            cache.mkdir()
            root = Path(tmp, "candidate")
            # Only the updater differs. Keep a real coverage assertion on both
            # sides without parsing the full suite four times in this unit test.
            baseline = Path(tmp, "baseline")
            copytree(CHECK.parents[1], baseline, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            (baseline / "templates/review/lib/selftest.sh").write_text(
                'if test -r update.sh; then\n  echo "ok    updater is readable"\nfi\n')
            self.assertIn("updater is readable", ways["cases_of"](baseline))
            copytree(baseline, root, symlinks=True)
            with (root / "update.sh").open("a") as out:
                out.write("\n# changed input\n")
            calls = []
            separate = []
            def probe(source, faults, check, progress, phase, shared, changed, clean, history, deferred):
                calls.append((source, faults))
                separate.append(changed)
                return ["missed"] if Path(source) == baseline else []
            with patch.dict(gate.__globals__, HERE=str(baseline / "tools"), try_all=lambda *_: [], prove=probe):
                self.assertIn("the changed check does not see: missed", gate(str(root), fault_cache=cache))
                self.assertIn("an update of the standards", {f[0] for f in calls[0][1].values()})
                key = ways["fault_key"](baseline, root / "tools/whole-way.py",
                                        ways["load"](str(CHECK.with_name("faults.py")), "base").FAULTS)
                (cache / key).write_text("broken")
                self.assertIn("the changed check does not see: missed", gate(str(root), fault_cache=cache))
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
                    self.assertIn("the changed check does not see: missed", gate(str(root), fault_cache=cache))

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
            def probe(tree, faults, check, progress, phase, shared, changed, clean, history, deferred):
                if str(tree) == str(root):
                    controls.extend(clean)
                    self.assertNotIn("stops: failed /qa", {item[0] for item in faults.values()})
                return []
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe), \
                    patch.dict(gate.__globals__, run_candidate=cmd):
                def failed(command, names, *, passed_controls, confirmed, priority):
                    confirmed.update(names)
                    return 1
                cmd.side_effect = failed
                self.assertTrue(gate(str(root)))
                self.assertEqual(cmd.call_count, 1)
                self.assertEqual(cmd.call_args.args[0][-2:], ['--only', 'stops: failed /qa'])
                self.assertIn('stops: a red check', controls)

                # With no completion record only the missing control may run
                # again for diagnostics. The original failure still stands.
                cmd.reset_mock()
                cmd.side_effect = None
                cmd.return_value = 1
                self.assertTrue(gate(str(root)))
                self.assertEqual(cmd.call_count, 2)
                for call in cmd.call_args_list:
                    self.assertEqual(call.args[1], ["stops: failed /qa"])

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
            unrelated = "stops: another task's file"
            for bad in [unrelated, names[0]]:
                def base_failure(*args):
                    return [(bad, "base failure", [])]
                with self.subTest(bad=bad), patch.dict(gate.__globals__, try_all=base_failure,
                                                       prove=lambda *_: [], run_candidate=cmd):
                    self.assertIn(bad + ": base failure", gate(str(root)))
                    self.assertEqual(cmd.call_args.args[1], names)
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
    def test_optional_probe_collection_falls_back_to_full_copy(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            lib = Path(tmp, "templates/review/lib")
            lib.mkdir(parents=True)
            (lib / "sample.sh").write_text("ok")
            (lib / "other.sh").write_text("untouched")
            for reader, way in (("shell_inputs", ways["STOP_WAY"]), ("reference_inputs", ways["TEXT_WAY"])):
                seen = []
                def run(command, names, *args, **kwargs):
                    if not args:
                        self.assertIsInstance(kwargs.get("control_fd"), int)
                    root = Path(command[command.index("--standards")+1])
                    seen.append(((root / "templates/review/lib/other.sh").read_text(),
                                 (root / "templates/review/lib/sample.sh").read_text()))
                    return int(bool(args))
                faults = {"first": (way, "sample.sh", "ok", "bad"),
                          "second": (way, "sample.sh", "ok", "worse")}
                with self.subTest(reader=reader), patch.dict(ways["prove"].__globals__,
                        run_candidate=run, **{reader: unittest.mock.Mock(side_effect=RuntimeError("read"))}):
                    self.assertEqual(ways["prove"](tmp, faults, shared=set()), ["first", "second"])
                    self.assertCountEqual(seen, [("untouched", "ok")]*2 +
                                          [("untouched", "bad"), ("untouched", "worse")])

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

            # Failure on the first invocation alone is not fault detection.
            helper = "def accepts_option(script, option):"
            checker.write_text(SOURCE.replace(helper, helper + """
    if not getattr(accepts_option, "seen", False):
        accepts_option.seen = True
        raise Broken("first call")"""))
            self.assertEqual(ways["prove"](tmp, issue, str(checker), shared=set()), ["missing"])

    def test_reference_reuse_needs_the_same_paths_and_option_sources(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            texts = root / "AGENTS.md"
            texts.write_text("Run `sample.sh --check` and `peer.py`")
            (lib / "sample.sh").write_text("case $1 in --check) ;; esac")
            peer = lib / "peer.py"
            peer.write_text("print(1)")
            shared = set()
            faults = {"example": (ways["TEXT_WAY"], "sample.sh", "--check", "--check-long")}
            with patch.dict(ways["prove"].__globals__, run_candidate=lambda *_: 0):
                def verify(count):
                    self.assertEqual(ways["prove"](tmp, faults, shared=shared), [])
                    self.assertEqual(len(shared), count)
                verify(1)
                peer.write_text("print(2)")
                verify(1)
                peer.unlink()
                verify(2)
                texts.write_text("Run `sample.sh --check`, `peer.py` and `peer.py --mode`")
                peer.write_text('parser.add_argument("--mode")')
                verify(3)
                peer.write_text('parser.add_argument("--other")')
                verify(4)

    def test_shell_reference_can_also_supply_an_option(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "AGENTS.md").write_text("Run `sample.sh --check` and `peer.sh`")
            script = lib / "sample.sh"
            script.write_text("case $1 in --check) ;; esac")
            peer = lib / "peer.sh"
            peer.write_text("echo old")
            faults = {"example": (ways["TEXT_WAY"], "sample.sh", "--check", "--other")}
            shared = set()
            with patch.dict(ways["prove"].__globals__, run_candidate=lambda *_: 0):
                def verify(count):
                    self.assertEqual(ways["prove"](tmp, faults, shared=shared), [])
                    self.assertEqual(len(shared), count)
                verify(1)
                peer.write_text("echo new")
                verify(1)
                script.write_text('. "$LIB_DIR/peer.sh"\ncase $1 in --check) ;; esac')
                verify(2)
                peer.write_text("case $1 in --check) ;; esac")
                verify(3)

    def test_multiple_mutations_use_one_pristine_first_call(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            lib = Path(tmp, "templates/review/lib")
            lib.mkdir(parents=True)
            (lib / "sample.sh").write_text("echo ok")
            Path(tmp, "update.sh").write_text("true")
            faults = {name: (ways["NAMES_WAY"], "sample.sh", "echo ok", name)
                      for name in ("broken", "different", "third")}
            seen = []
            def run(command, names, *args):
                root = Path(command[command.index("--standards")+1])
                seen.append((root / "templates/review/lib/sample.sh").read_text())
                return 0
            with patch.dict(ways["prove"].__globals__, run_candidate=run):
                self.assertEqual(ways["prove"](tmp, faults, shared=set()), [])
            self.assertCountEqual(seen, ["echo ok", *faults])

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
                self.assertEqual(called.call_count, 2)
                self.assertEqual(sum("pass_fds" in c.kwargs for c in called.call_args_list), 1)
                (root / "AGENTS.md").write_text("No command")
                self.assertEqual(ways["prove"](tmp, faults, shared=shared), ["example"])
                self.assertEqual(called.call_count, 4)
                self.assertEqual(sum("pass_fds" in c.kwargs for c in called.call_args_list), 2)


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
                self.assertEqual(called.call_count, 2)
                self.assertEqual(sum("pass_fds" in c.kwargs for c in called.call_args_list), 1)
                (root / "update.sh").write_text("echo changed")
                self.assertEqual(run("git diff --name-only"), [])
                self.assertEqual(called.call_count, 4)
                self.assertEqual(sum("pass_fds" in c.kwargs for c in called.call_args_list), 2)
                self.assertEqual(run("true"), ["example"])
                self.assertEqual(run("true"), ["example"])
                self.assertEqual(called.call_count, 8)
                self.assertEqual(sum("pass_fds" in c.kwargs for c in called.call_args_list), 4)


class Resume(unittest.TestCase):
    def test_fault_rejection_survives_another_worker_exception(self):
        prove = ways["prove"]
        faults = {key: (key, "file.sh", "ok", "bad") for key in ("lost", "missed")}
        error = RuntimeError("worker died")
        def run(command, names, *args, **kwargs):
            if names == ["lost"]:
                raise error
            return 1
        errors = {}
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp), \
                patch.dict(prove.__globals__, run_candidate=run, broken=lambda *_: tmp):
            self.assertEqual(prove(tmp, faults, clean_ways=set(faults), deferred=errors), ["missed"])
        self.assertIs(errors["lost"], error)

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
                for name in ("candidate-faults", "verified-inputs", "base-faults"):
                    (folder / name).write_text(str(len(attempts) + (5 if name == "base-faults" else 0)) * 64)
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
                                  for digit in "234"} | {digit * 64 for digit in "789"})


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

    def test_pristine_fallback_child_does_not_acquire_another_slot(self):
        with tempfile.TemporaryDirectory() as tmp, self.pool["worker"]() as slot:
            root = Path(tmp)
            for name in ("faults.py", "stand-ins"):
                (root / name).symlink_to(CHECK.parent / name)
            checker = root / CHECK.name
            checker.write_text(SOURCE)
            workers = CHECK.with_name("check_workers.py").read_text()
            (root / "check_workers.py").write_text(workers + """
def capacity():
    return 1
def worker(stop=None):
    raise AssertionError("child requested a second slot")
""")
            command = [sys.executable, str(checker), "--standards", str(CHECK.parents[1]),
                       "--only", ways["TEXT_WAY"]]
            self.assertEqual(ways["run_candidate"](command, [ways["TEXT_WAY"]],
                                                   control_fd=slot.fileno()), 0)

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


class ProofInputs(unittest.TestCase):
    def test_continued_substitution_keeps_the_opening_quote(self):
        lines = ['v="$(printf \'first\n', 'second\' ' + chr(92) + '\n',
                 ' input)" && holds "value" test -n "$v"\n', 'holds "other" true\n']
        rows = {1: [(False, lines[1].rstrip())]}
        command = ways["site_command"](lines, 3, rows)
        self.assertIn("first", command)
        self.assertIn('holds "value"', command)
        self.assertNotIn("other", command)
        with self.assertRaises(ValueError):
            ways["site_command"](lines[2:], 1, {})

    def test_pool_metadata_is_not_a_scenario_input_unless_read(self):
        for line, extra in (
                ('    workers = check_workers()', '    snapshot_key([os.path.dirname(workers["__file__"])])'),
                ('    workers = check_workers()', '    snapshot_key([os.path.dirname(check_workers()["__file__"])])'),
                ('    root = tempfile.mkdtemp(dir=folder)', '    snapshot_key([os.path.dirname(check_workers()["__file__"])])')):
            prefix, runner = SOURCE.split("def halved(", 1)
            altered = prefix + "def halved(" + runner.replace(line, line + "\n" + extra, 1)
            self.assertNotEqual(altered, SOURCE)
            with self.subTest(extra=extra):
                self.assertIsNone(Repeat().plan(altered, altered + "\n# changed\n"))

    def test_indirect_source_input_of_runner(self):
        line = '    before = world.merged_files()'
        altered = SOURCE.replace(line, '''    world.shell("cat " + check_workers()["__file__"].replace("check_workers.py", "whole-" + "way.py"))
''' + line)
        self.assertNotEqual(altered, SOURCE)
        self.assertIsNone(Repeat().plan(altered, altered + '\n# changed\n'))

    def test_guard_is_part_of_success(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(test, notice):
                script.write_text(f'if {test}; then\n  {notice}\nelse\n  exit 1\nfi\n')
                return ways['cases_of'](tmp)
            message = 'assertion_passed "count unchanged"'
            good = cases('[ "$before" = "$after" ]', message)
            legacy = cases('[ "$before" = "$after" ]', 'echo "ok    count unchanged"')
            self.assertTrue(list(ways['lost_cases'](good, cases("true", message))))
            self.assertEqual(good, legacy)

    def test_guards_follow_shell_blocks_independently_of_layout(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for before, after in (("", ""), ("if true; then\n", "fi\n"),
                                  ("if false; then :; else\n", "fi\n"),
                                  ("cat <<'EOF'\nif false; then\nEOF\n", "")):
                for indent in ("", "  ", "\t"):
                    with self.subTest(prefix=before, indent=indent):
                        def record(predicate):
                            script.write_text(before + f"  if {predicate}; then\n" +
                                              indent + 'assertion_passed "file exists"\n' +
                                              "else\nexit 1\n fi\n" + after)
                            return ways["cases_of"](tmp)
                        self.assertEqual(list(ways["lost_cases"](record("test -f required"),
                                                                record("true"))),
                                         ["file exists", "exit status of final if"] if after else ["file exists"])

    def test_nested_helper_condition(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            body = """check() {
  if [ "$actual" = "$expected" ]; then
    assertion_passed "$1"
  else
    exit 1
  fi
}
wrapper() {
  check "$1"
}
wrapper "exit code"
holds "separate" true
"""
            script.write_text(body)
            original = ways["cases_of"](tmp)
            script.write_text(body.replace('[ "$actual" = "$expected" ]', "true"))
            self.assertEqual(list(ways["lost_cases"](original, ways["cases_of"](tmp))), ["exit code"])


class ArithmeticInputs(unittest.TestCase):
    def test_pathname_expansion_precedes_successful_builtin(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, succeeds):
                script.write_text(text + "\n")
                run = subprocess.run(["bash", str(script)], cwd=work, capture_output=True, timeout=5)
                self.assertEqual(run.returncode == 0, succeeds, run.stderr)
                return ways["cases_of"](work)
            setup = "pattern='missing/*'\nshopt -s failglob\n"
            empty = cases(setup + "true", True)
            for head in (":", "true", "echo", 'printf "%s"'):
                for arg in ("missing/*", "missing/?", "missing/[ab]", "$pattern", '"missing/"*'):
                    with self.subTest(head=head, arg=arg):
                        text = setup + head + " " + arg
                        failed = cases(text, False)
                        self.assertTrue(list(ways["uncovered_cases"](failed, empty)))
                        passing = cases(text.replace("-s failglob", "-u failglob"), True)
                        self.assertTrue(list(ways["uncovered_cases"](failed, passing)))
            for arg in ("'missing/*'", '"$pattern"', r"missing/\*", "ok # missing/*"):
                self.assertEqual(cases(setup + ": " + arg, True), empty)

    def test_expansion_failure_precedes_successful_builtin(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, succeeds):
                text = "word=abc\narr=(abc)\n" + text
                script.write_text(text)
                run = subprocess.run(["bash", "-c", text], capture_output=True, timeout=5)
                self.assertEqual(run.returncode == 0, succeeds, run.stderr)
                return ways["cases_of"](work)
            empty = cases("count=0\ntrue\n", True)
            for head in (":", "true", "echo", 'printf "%s"'):
                for expr in ('"${word!bad}"', "$((10 / count))", '"$((10 % count))"', '$[10/count]',
                             '"${word:10/count:1}"', '"${word:0:10/count}"', '"${arr[10/count]}"'):
                    with self.subTest(head=head, expr=expr):
                        text = "count=0\n" + head + " " + expr + "\n"
                        failed = cases(text, False)
                        self.assertTrue(list(ways["uncovered_cases"](failed, empty)))
                        passed = cases(text.replace("count=0", "count=2").replace("word!bad", "word"), True)
                        self.assertTrue(list(ways["uncovered_cases"](failed, passed)))
            for arg in ("'$((10 / count))'", '"\\$((10 / count))"', 'ok # $((10 / count))'):
                self.assertEqual(cases("count=0\n: " + arg + "\n", True), empty)

    def test_arithmetic_operands_can_themselves_write_to_other_names(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for rhs in ('"value=1"', "'++value'", 'alias', '"$alias"'):
                for command in (': $((expr))', 'let expr', '((expr))', ': "${word:expr:1}"'):
                    start = 'word=abc\nvalue=0\nalias="value+=1"\nexpr=' + rhs + '\n'
                    end = 'holds "result" test "$value" = 0\n'
                    with self.subTest(rhs=rhs, command=command):
                        program = start + command + '\necho "$value"\n'
                        self.assertEqual(subprocess.check_output(
                            ["bash", "-p"], input=program, text=True, timeout=5).strip(), "1")
                        self.assertEqual(list(ways["uncovered_cases"](
                            cases(start + command + "\n" + end), cases(start + end))), ["result"])

    def test_recursive_arithmetic_read_follows_aliases(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for read in ("$((alias))", "$[alias]", "${array[alias]}", "${word:alias:1}"):
                after = 'alias=other\nother=probe\nholds "result" test "' + read + '" = 0\n'
                with self.subTest(read=read):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases("probe=0\nprobe=$(printf 2)\n"+after),
                        cases("probe=0\n"+after))), ["result"])

    def test_integer_attributes_evaluate_bare_and_nested_names(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for declaration in ("declare -i value", "typeset -ix value", "declare -x -i value"):
                for expression in ("probe", "alias", "probe+1"):
                    after = 'alias=probe\n'+declaration+'\nvalue='+expression+'\nholds "result" test "$value" = 0\n'
                    with self.subTest(declaration=declaration, expression=expression):
                        self.assertEqual(list(ways["uncovered_cases"](
                            cases("probe=0\nprobe=$(printf 2)\n"+after),
                            cases("probe=0\n"+after))), ["result"])

    def test_inventory_matches_observed_bash_writes(self):
        import subprocess
        forms = (': $((%s))', ': "$((%s))"', 'let "%s"', '((%s))', ': $[%s]', ": '$((%s))'")
        expressions = ("value=probe", "value += probe", "++value", "value++", "value |= 1",
                       "value = (probe + 1)", "value==probe", "other=probe")
        forms += (': "${array[%s]}"', ': "${word:%s:1}"', ': "${word:0:%s}"',
                  'array[%s]=a', ": '${array[%s]}'")
        forms += ('unset "array[%s]"',
                  "unset 'array[%s]'", 'let "array[%s]=7"', "let 'array[%s]=7'",
                  ': "array[%s]"')
        commands = [form % expr for expr in expressions for form in forms]
        # Older Bash versions split unquoted spaces in compound assignments.
        commands.extend(form % expr for expr in expressions if " " not in expr
                        for form in ('array=( [%s]=abc )', 'array+=([%s]=abc)'))
        start = "array=(a b c d e)\nword=abcde\nvalue=0\nprobe=3\n"
        end = 'holds "fresh" test "$value" = 0\n'
        program = "".join(start + cmd + '\necho "$value"\n' for cmd in commands)
        values = subprocess.check_output(["bash", "-p"], input=program, text=True, timeout=10).splitlines()
        self.assertEqual(len(values), len(commands))
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            default = cases(start + end)
            for cmd, value in zip(commands, values):
                with self.subTest(cmd=cmd):
                    original = cases(start + cmd + "\n" + end)
                    self.assertEqual(list(ways["uncovered_cases"](original, default)),
                                     ["fresh"] if value != "0" else [])
            for cmd in ('let "value=probe"', "let 'value=probe'", 'builtin let value=probe',
                        '((value=probe))', ': $((value=probe))', ': $[value=probe]'):
                source = start + cmd + "\n" + end
                with self.subTest(input=cmd):
                    self.assertEqual(list(ways["uncovered_cases"](
                        cases(source), cases(source.replace("probe=3", "probe=0")))), ["fresh"])


class HelperWrites(unittest.TestCase):
    def test_continued_helper_carries_the_executable_binding(self):
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(target="false", call="run"):
                script.write_text("fn=" + target + "\nrun() {\n  MODE=x " + chr(92)
                                  + '\n    "$fn"\n}\nholds first true\n' + call + "\n")
                return ways["cases_of"](work)
            before = cases()
            self.assertTrue(list(ways["uncovered_cases"](before, cases(call=""))))
            self.assertTrue(list(ways["uncovered_cases"](before, cases(target="true"))))

    def test_implicit_failure_is_a_check_even_without_a_label(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, status):
                script.write_text('holds() { shift; "$@"; }\nholds first true\n' + body + '\ntrue\n')
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, status, result.stderr)
                return ways["cases_of"](work)
            for option in ("set -e", "set -eu", "set -uo pipefail -e", "set -o errexit",
                           "builtin set -e", "set -e; echo ready",
                           'flag=-e\nset "$flag"', 'flag=-eu\nset "$flag"',
                           "shopt -so {errexit,nounset}", "shopt -so err{exit,exit}",
                           "set -o {errexit,pipefail}", "set {-e,-u}", "set -{e,u}",
                           "shopt -s -o errexit", "builtin shopt -so errexit",
                           "command shopt -os pipefail errexit", "mode=errexit; shopt -so \"$mode\""):
                for predicate in ("test -s /dev/null", "false", "grep x /dev/null",
                                  "verify() { false; }\nverify"):
                    with self.subTest(option=option, predicate=predicate):
                        before = cases(option + "\n" + predicate, 1)
                        for after in (cases(option, 0), cases(predicate, 0),
                                      cases(option + "\nset +e\n" + predicate, 0)):
                            self.assertTrue(list(ways["uncovered_cases"](before, after)))
            for text in ('echo "set -e"', '# set -e', 'set -- -e', 'set -uo pipefail',
                         'shopt -s nullglob', 'shopt -so pipefail', 'echo "shopt -so errexit"'):
                self.assertEqual(cases(text, 0), cases("", 0))

    def test_caller_location_can_control_a_helper_failure(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def run(gap, fails):
                body = 'guard() {\n if [ "${BASH_LINENO[0]}" = 6 ]; then\n test -s /dev/null || exit 1\n fi\n}\n'
                script.write_text(body + gap + "guard\ntrue\n")
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), fails, result.stderr)
                return ways["cases_of"](work)
            self.assertTrue(list(ways["uncovered_cases"](run("", True), run("# moved\n", False))))

    def test_inner_caller_moves_even_when_outer_call_stays_put(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def run(first, second, fails):
                body = 'guard() {\n if [ "${BASH_LINENO[0]}" = 7 ]; then\n test -s /dev/null || exit 1\n fi\n}\n'
                script.write_text(body + "outer() {\n" + first + " guard\n" + second + "}\nouter\ntrue\n")
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), fails, result.stderr)
                return ways["cases_of"](work)
            before = run("", "# comment\n", True)
            after = run("# comment\n", "", False)
            self.assertTrue(list(ways["uncovered_cases"](before, after)))

    def test_required_nested_indices_cannot_disappear(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def run(check, fails):
                script.write_text("i=(1)\nj=(0)\na=(ok)\n" + check + "\ntrue\n")
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), fails, result.stderr)
                return ways["cases_of"](work)
            empty = run("", False)
            for expr in ("${a[i[0]]:?required}", "${a[i[j[0]]]?missing}", "${a[${i[0]}]:?missing}"):
                for form in (': "' + expr + '"', ': <<EOF\n' + expr + '\nEOF'):
                    with self.subTest(form=form):
                        self.assertTrue(list(ways["uncovered_cases"](run(form, True), empty)))
                self.assertEqual(run(": '" + expr + "'", False), empty)

    def test_posix_mode_can_make_special_builtin_redirections_fatal(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def run(body, fails):
                script.write_text(body + "\ntrue\n")
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), fails, result.stderr)
                return ways["cases_of"](work)
            for mode in ("set -o posix", "shopt -so posix", "POSIXLY_CORRECT=1"):
                for body in (": < /dev/null/missing", "export x=1 > /dev/null/missing",
                             "f() { : < /dev/null/missing; }\nf"):
                    with self.subTest(mode=mode, body=body):
                        failed = run(mode + "\n" + body, True)
                        self.assertTrue(list(ways["uncovered_cases"](failed, run(mode, False))))
                        self.assertTrue(list(ways["uncovered_cases"](failed, run(body, False))))

    def test_line_sensitive_checks_keep_their_source_location(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def run(body, fails):
                script.write_text(body)
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), fails, result.stderr)
                return ways["cases_of"](work)
            for guard in ('[ "$LINENO" = 1 ]', '(( LINENO == 1 ))', '[ "${LINENO}" = 1 ]'):
                body = f"if {guard}; then\n test -s /dev/null || exit 1\nfi\ntrue\n"
                with self.subTest(guard=guard):
                    failed = run(body, True)
                    moved = run("# comment\n" + body, False)
                    self.assertTrue(list(ways["uncovered_cases"](failed, moved)))
                    self.assertEqual(failed, run(body + "# comment\n", True))
            plain = "test -s /dev/null || exit 1\ntrue\n"
            self.assertEqual(run(plain, True), run("# comment\n" + plain, True))

    def test_substring_depends_on_prior_offset_assignment(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for parameter in ("?", "$", "0", "#", "1"):
                with self.subTest(parameter=parameter):
                    def run(binding, fails):
                        body = 'set -- value\n' + binding + '\nset -u\n: "${' + parameter + ':missing}"\ntrue\n'
                        result = subprocess.run(["bash", "-c", body], capture_output=True, timeout=5)
                        self.assertEqual(bool(result.returncode), fails, result.stderr)
                        script.write_text(body)
                        return ways["cases_of"](work)
                    failed = run("unset missing", True)
                    passed = run("missing=1", False)
                    self.assertTrue(list(ways["uncovered_cases"](failed, passed)))

    def test_bare_arithmetic_can_abort_under_nounset(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, fails):
                body = "unset missing\nset -u\n" + text + "\ntrue\n"
                script.write_text(body)
                for args in ([str(script)], ["-c", body]):
                    run = subprocess.run(["bash", *args], capture_output=True, timeout=5,
                                         env=dict(os.environ, LC_ALL="C"))
                    self.assertEqual(b"unbound variable" in run.stderr, fails, run.stderr)
                    if args[0] == "-c" or not fails:
                        self.assertEqual(bool(run.returncode), fails, run.stderr)
                return ways["cases_of"](work)
            empty = cases("", False)
            for read in (': "${?:missing}"', ': "${0:0:missing}"', ': "${$:missing}"',
                         "(( (1) + missing ))", "a=(ok)\nunset 'a[missing]'",
                         ': "$[missing+1]"', ': "$(( (1) + missing ))"',
                         ': "$((1 + (2) + missing))"', 'true "$[2 + missing]"',
                         "let missing+1", "builtin let 'missing + 1'", "command let missing+1",
                         "[[ missing -gt 0 ]]", "((missing+1))", "declare -i n\nn=missing+1",
                         "verify() { let missing+1; }\nverify", "a[missing]=1"):
                with self.subTest(read=read):
                    failed = cases(read, True)
                    self.assertTrue(list(ways["uncovered_cases"](failed, empty)))
                    passed = cases(read.replace("missing", "2"), False)
                    self.assertTrue(list(ways["uncovered_cases"](failed, passed)))
            for safe in ("echo 'let missing'", "echo '[[ missing -gt 0 ]]'", "true # let missing"):
                self.assertEqual(cases(safe, False), empty)

    def test_unbound_reads_can_abort_before_a_passing_check(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, failed=False):
                script.write_text('holds() { shift; "$@"; }\nunset v\n' + body + '\nholds last true\n')
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), failed, result.stderr)
                return ways["cases_of"](work)
            for option in ("set -uo pipefail", "set -o nounset", "shopt -so nounset"):
                empty = cases(option)
                for read in (': "$v"', ': "$1" || true', 'a=$v', 'echo "${v}"',
                             'echo "$v" >/dev/null', 'verify() { : "$v"; }\nverify'):
                    with self.subTest(option=option, read=read):
                        before = cases(option + '\n' + read, True)
                        self.assertTrue(list(ways["uncovered_cases"](before, empty)))
                        self.assertTrue(list(ways["uncovered_cases"](before, cases(read))))
                for safe in ("echo '$v'", 'echo "${v-}"', ': "${v:-ok}"', 'echo ok', ': "$?"'):
                    with self.subTest(option=option, safe=safe):
                        self.assertEqual(cases(option + '\n' + safe), empty)
            # Bash may resume on the next line after an arithmetic
            # error. Check the diagnostic separately from the exit status.
            script.write_text('holds() { shift; "$@"; }\nunset v\nset -u\n((v+1))\nholds last true\n')
            run = subprocess.run(["bash", str(script)], capture_output=True, timeout=5,
                                 env=dict(os.environ, LC_ALL="C"))
            self.assertIn(b"unbound variable", run.stderr)
            before = ways["cases_of"](work)
            self.assertTrue(list(ways["uncovered_cases"](before, cases("set -u"))))
            helper = 'verify() { : "$v"; }\n'
            before = cases(helper + "set -u\nverify", True)
            self.assertTrue(list(ways["uncovered_cases"](before, cases(helper + "verify"))))

    def test_continued_arguments_do_not_become_independent_checks(self):
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text('holds() { shift; "$@"; }\nset -u\n' + text + '\n')
                return ways["cases_of"](work)
            for head in ('holds "case" test', 'printf "%s"'):
                with self.subTest(head=head):
                    direct = cases(head + ' "$required"')
                    folded = cases(head + ' ' + chr(92) + '\n  "$required"')
                    self.assertEqual(len(folded), 1)
                    self.assertEqual(folded, direct)
                    self.assertTrue(list(ways["uncovered_cases"](folded, cases(head + ' ok'))))

            for argument in ('set -e', 'exit 1', 'exec false'):
                with self.subTest(argument=argument):
                    self.assertEqual(cases("echo " + chr(92) + "\n  " + argument + "\ntrue"),
                                     cases("echo " + argument + "\ntrue"))

    def test_modes_never_credit_blank_lines_comments_or_quoted_options(self):
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text('holds() { shift; "$@"; }\n' + text + '\nholds last true\n')
                return ways["cases_of"](work)
            for option in ("set -e", "set -eu"):
                with self.subTest(option=option):
                    before = cases(option + "\n\n  \n# note\nfalse")
                    after = cases(option + "\nfalse")
                    self.assertEqual(list(ways["uncovered_cases"](before, after)), [])
                    self.assertEqual(before, after)
                    self.assertTrue(list(ways["uncovered_cases"](before, cases(option))))
            slash = chr(92) + chr(10)
            continued = 'echo ' + slash + '"is set "' + slash + '"here"'
            self.assertEqual(cases(continued + '\n\ntrue'), cases('echo "is set here"\ntrue'))

    def test_terminal_status_and_expanding_documents_are_observable(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, failed=False):
                script.write_text('holds() { shift; "$@"; }\nunset v\nholds first true\n' + text + '\n')
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), failed, result.stderr)
                return ways["cases_of"](work)
            empty = cases("")
            for end in ("printf %d abc", "printf %", "printf -v 1 x",
                        "test -s /dev/null", "false", "[ -s /dev/null ]", "grep x /dev/null",
                        "f() { false; }\nf", "true | false", "true && false"):
                with self.subTest(end=end):
                    before = cases(end + "\n# trailing note\n", True)
                    self.assertTrue(list(ways["uncovered_cases"](before, empty)))
                    self.assertTrue(list(ways["uncovered_cases"](before, cases(end + "\ntrue"))))
            for end in ('set -u\nv=\ntest -n "$v"', '! true', 'echo ok >/dev/null/no',
                        'if true; then\n false\nfi'):
                with self.subTest(end=end):
                    before = cases(end, True)
                    self.assertTrue(list(ways["uncovered_cases"](before, cases(end + "\ntrue"))))
            branch = cases("if true; then\n false\nfi", True)
            self.assertTrue(list(ways["uncovered_cases"](branch, cases("if true; then\n true\nfi"))))
            # The documents below end with true. Match that final status
            # so the control differs only in the document expansion.
            empty = cases("true")
            for mode, value in (("", "${v:?required}"), ("set -u", "$v")):
                for payload in (value, "# " + value, "'" + value + "'", "item " + chr(92) + "\n" + value):
                    with self.subTest(mode=mode, payload=payload):
                        def doc(body, quoted=False):
                            return mode + "\n: <<" + ("'END'" if quoted else "END") + "\n" + body + "\nEND\ntrue"
                        before = cases(doc(payload), True)
                        self.assertTrue(list(ways["uncovered_cases"](before, cases(doc("ok")))))
                        self.assertEqual(cases(doc(payload, True)), empty)
                for data in ("exit 1", chr(92) + value, "${v-ok}"):
                    self.assertEqual(cases(doc(data)), empty)

    def test_helper_boundary_keeps_trailing_checks(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, failed):
                script.write_text('holds() { shift; "$@"; }\nholds first true\n' + text + '\n')
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), failed, result.stderr)
                return ways["cases_of"](work)
            for definition in ("unused() { :; }", "unused() {\n :\n}", "unused() ( : )",
                               "function unused { echo '}' ; }"):
                for suffix in ("; test -s /dev/null || exit 1", " && false", "; false"):
                    with self.subTest(definition=definition, suffix=suffix):
                        before = cases(definition + suffix, True)
                        self.assertTrue(list(ways["uncovered_cases"](before, cases(definition, False))))
                        self.assertTrue(list(ways["uncovered_cases"](before, cases(definition + "; true", False))))
            self.assertEqual(cases("unused() { :; } # note", False), cases("unused() { :; }", False))

    def test_forwarded_status_keeps_the_producer(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, failed):
                script.write_text('holds() { shift; "$@"; }\nholds first true\n' + text + '\n')
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), failed, result.stderr)
                return ways["cases_of"](work)
            for consume in ("exit", "exit # keep result", "builtin exit", "command exit",
                            "exit $?", 'exit "$?"', "exit --", "return"):
                for source in ("test -s /dev/null", "if true; then\n false\nfi"):
                    with self.subTest(consume=consume, source=source):
                        def body(cmd):
                            value = cmd + "\n# comment\n\n" + consume
                            if consume == "return":
                                return "run() {\n" + value + "\n}\nrun"
                            return value
                        before = cases(body(source), True)
                        self.assertTrue(list(ways["uncovered_cases"](before, cases(body("true"), False))))

    def test_expansion_belongs_to_the_entire_quoted_word(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def trial(word, failed):
                script.write_text('holds() { shift; "$@"; }\nunset v\nset -u\n: ' + word +
                                  '\nholds last true\n')
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(bool(result.returncode), failed, result.stderr)
                return ways["cases_of"](work)
            empty = trial('"first\nlast"', False)
            for expansion in ('${v:?required}', '$v', '${v}'):
                with self.subTest(expansion=expansion):
                    before = trial('"first\n' + expansion + '\nlast"', True)
                    self.assertTrue(list(ways["uncovered_cases"](before, empty)))
                    self.assertEqual(trial("'first\n" + expansion + "\nlast'", False), empty)

    def test_nonlocal_failure_paths_survive_comparison(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            Path(work, "stop.sh").write_text("exit 1\n")
            def cases(body, status):
                script.write_text('holds() { shift; "$@"; }\nholds first true\n' + body + '\ntrue\n')
                result = subprocess.run(["bash", str(script)], cwd=work, capture_output=True, timeout=5)
                self.assertEqual(result.returncode, status, result.stderr)
                return ways["cases_of"](work)
            empty = cases("", 0)
            for action in ("exec false", "exec -c false", "builtin exec false",
                           "command exec false", "command -p exec false", "2>/dev/null exec false",
                           "eval 'exit 1'", "source ./stop.sh", ". ./stop.sh",
                           "trap 'exit 1' EXIT", "ex'ec' false"):
                with self.subTest(action=action):
                    previous = cases("test -s /dev/null || " + action, 1)
                    self.assertTrue(list(ways["uncovered_cases"](previous, empty)))
                    passed = cases("test ! -s /dev/null || " + action, 0)
                    self.assertTrue(list(ways["uncovered_cases"](previous, passed)))
            for expansion in (': "${absent:?missing}"', ': ${absent?}', 'echo "${absent:?}"'):
                with self.subTest(expansion=expansion):
                    previous = cases("unset absent\n" + expansion, 1)
                    self.assertTrue(list(ways["uncovered_cases"](previous, empty)))
            for text in ('printf "%s" "exec false"', '# exec false', 'echo trap', 'echo .',
                         "echo '${absent:?missing}'", 'echo # ${absent?}', 'exec 3>log',
                         'echo ${absent-?}', 'command -v exec'):
                self.assertEqual(cases(text, 0), empty)

    def test_output_failure_is_observable(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, succeeds):
                script.write_text(text + "\n")
                run = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(run.returncode == 0, succeeds, run.stderr)
                return ways["cases_of"](work)
            for close in ("exec 1>&-", "close() { exec >&-; }\nclose"):
                for write in ("echo message", "printf ok", 'printf "%s" message'):
                    with self.subTest(close=close, write=write):
                        failed = cases(close + "\n" + write, False)
                        for passing in (write, close + "\ntrue", close + "\n" + write + "\ntrue"):
                            self.assertTrue(list(ways["uncovered_cases"](failed, cases(passing, True))))

    def test_explicit_failure_paths_are_not_silent(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, status):
                script.write_text('holds() { shift; "$@"; }\nholds first true\n' + body + '\n')
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, status, result.stderr)
                return ways["cases_of"](work)
            empty = cases("", 0)
            for failure in ("test -s /dev/null || exit 1", "false || builtin exit 1",
                            "false || > /dev/null exit 1", "false || 2>/dev/null command exit 1",
                            "true && { echo failed; command exit 1; }",
                            "if ! test -s /dev/null; then\n exit 1\nfi",
                            "false ||\n exit 1", "status=1\nfalse || exit \"$status\"",
                            "verify() { test -s /dev/null || return 1; }\nverify"):
                with self.subTest(failure=failure):
                    previous = cases(failure, 1)
                    self.assertTrue(list(ways["uncovered_cases"](previous, empty)))
            # A comment leaves the prior assertion in charge of the status.
            # A successful command replaces that status without adding a check.
            self.assertEqual(cases("# exit 1", 0), empty)
            success = cases("true", 0)
            self.assertTrue(list(ways["uncovered_cases"](empty, success)))
            # Test the quoted exit separately from the success of writing stdout.
            for text in ('echo "exit 1"\ntrue', 'true # exit 1', 'exit 0'):
                with self.subTest(text=text):
                    self.assertEqual(cases(text, 0), success)

    def test_static_forwarder_keeps_its_calls_and_definition(self):
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, call):
                script.write_text('forward() {\n  ' + body + '\n}\nholds first true\n' + call)
                return ways["cases_of"](work)
            body = '(cd "$work" && "$@" run.sh)'
            call = "forward env\n"
            continued = body + " " + chr(92) + "\n >log"
            self.assertTrue(list(ways["uncovered_cases"](cases(continued, call), cases(continued, ""))))
            original = cases(body, call)
            self.assertFalse(list(ways["uncovered_cases"](original, cases(body, call))))
            for changed in (cases(body, ""), cases(body, "forward true\n"),
                            cases(body.replace("run.sh", "other.sh"), call)):
                self.assertTrue(list(ways["uncovered_cases"](original, changed)))

    def test_indirect_command_cannot_disappear_from_static_coverage(self):
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for form in ('"$fn"', '$fn', '"${fn}"', 'false || "$fn"', 'MODE=x "$fn"',
                         'if true; then "$fn" second false; fi #', '>out "$fn"', '$(printf holds)',
                         'MODE=x ' + chr(92) + '\n "$fn"'):
                with self.subTest(form=form):
                    script.write_text('fn=holds\nholds first true\n' + form + ' second false\n')
                    with self.assertRaises(ValueError):
                        ways["cases_of"](work)
            # A command name used as data creates no indirect call. Only
            # the terminal write itself carries an additional exit status.
            output = 'fn=holds\nholds first true\nprintf "%s" "$fn"\n'
            script.write_text(output + 'true\n')
            plain = ways["cases_of"](work)
            self.assertEqual(list(plain), ["holds first true"])
            script.write_text(output)
            self.assertEqual(len(list(ways["uncovered_cases"](ways["cases_of"](work), plain))), 1)

    def test_failure_status_is_observable_even_when_the_counter_is_unchanged(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, status):
                script.write_text('FAILURES=1\n' + body + '\ntrue\n')
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, status)
                return ways["cases_of"](work)
            empty = cases("", 0)
            for status in ("$FAILURES", '"${FAILURES}"', "$?", '"$other"'):
                for command in ("exit", "builtin exit"):
                    with self.subTest(status=status, command=command):
                        line = 'other=1; false || ' + command + ' ' + status
                        failed = cases(line, 1)
                        self.assertTrue(list(ways["uncovered_cases"](failed, empty)))
                        self.assertTrue(list(ways["uncovered_cases"](failed, cases(line.replace("false", "true"), 0))))

    def test_counter_can_change_through_an_indirect_write(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, expected):
                script.write_text('FAILURES=0\nname=FAIL\nname+=URES\n' + body + '\ntrue\n')
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, expected)
                return ways["cases_of"](work)
            for write in ('printf -v "$name" %s 1', 'read "$name" <<< 1'):
                with self.subTest(write=write):
                    old = cases(write + '\nexit "$FAILURES"', 1)
                    self.assertTrue(list(ways["uncovered_cases"](old, cases(write, 0))))

    def test_counter_as_an_operand_is_still_an_obligation(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, status):
                script.write_text('FAILURES=0\n' + body + '\nexit "$FAILURES"\n')
                self.assertEqual(subprocess.run(['bash', str(script)], capture_output=True).returncode, status)
                return ways["cases_of"](work)
            empty = cases("", 0)
            for write in ('builtin let FAILURES+=1', 'command let "FAILURES += 1"',
                          'printf x%n FAILURES', 'printf "x%n" "FAILURES"',
                          'fmt=x%n && printf "$fmt" FAILURES',
                          'printf -v FAILURES %s 1', 'printf -vFAILURES %s 1',
                          'builtin printf -v"FAILURES" %s 1', 'read FAILURES <<< 1',
                          'declare -i FAILURES=1', 'let "++FAILURES"',
                          ': "$((FAILURES += 1))"', 'let "FAIL""URES+=1"'):
                with self.subTest(write=write):
                    before = cases("false || " + write, 1)
                    self.assertTrue(list(ways["uncovered_cases"](before, empty)))
                    self.assertTrue(list(ways["uncovered_cases"](before, cases("true || " + write, 0))))
            for text in ('echo "hello" # $((FAILURES++))', 'exit "${FAILURES}"',
                         '# FAILURES=1', 'echo "FAILURES=1"', 'true # let FAILURES+=1',
                         'printf "%s" "FAILURES=1"', 'cat <<EOF\nFAILURES=1\nEOF'):
                with self.subTest(text=text):
                    self.assertEqual(cases(text, 0), empty)

    def test_counter_after_a_command_boundary_keeps_the_predicate(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, status):
                script.write_text('FAILURES=0\n' + body + '\nexit "$FAILURES"\n')
                self.assertEqual(subprocess.run(['bash', str(script)]).returncode, status)
                return ways["cases_of"](work)
            empty = cases("", 0)
            self.assertEqual(cases('printf %s "false || FAILURES=1" >/dev/null', 0), empty)
            for block in ('test -n "" || FAILURES=$((FAILURES + 1))',
                          'test -z x && : || ((++FAILURES))',
                          'if test -z ""; then let FAILURES+=1; fi',
                          'test -n "" ||\n  FAILURES=$((FAILURES + 1))'):
                with self.subTest(block=block):
                    failed = cases(block, 1)
                    self.assertTrue(list(ways["uncovered_cases"](failed, empty)))
                    passed = cases(block.replace('""', 'yes').replace('-z x', '-z ""'), 0)
                    self.assertTrue(list(ways["uncovered_cases"](failed, passed)))

    def test_independent_failure_requires_its_own_evidence(self):
        import subprocess
        context = runpy.run_path(str(CHECK.with_name("selftest_context.py")))
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            prefix = 'FAILURES=0\nholds() { true; }\nholds "other" true\n'
            for increment in ("FAILURES=$((FAILURES + 1))", "((++FAILURES))", "let FAILURES+=1"):
                block = 'if true; then\n  ' + increment + '\nfi\n'
                def cases(body, code):
                    script.write_text(prefix + body + 'exit "$FAILURES"\n')
                    self.assertEqual(subprocess.run(['bash', str(script)]).returncode, code)
                    return ways["cases_of"](work)
                with self.subTest(increment=increment):
                    old = cases(block, 1)
                    self.assertTrue(list(ways["uncovered_cases"](old, cases("", 0))))
                    self.assertTrue(list(ways["uncovered_cases"](old, cases(block.replace("if true", "if false"), 0))))
                    with self.assertRaisesRegex(ValueError, "missing direct success"):
                        list(context["assertion_sites"]('holds "other" true\n' + block, paths=True))

    def test_punctuated_helper_preserves_each_call(self):
        import subprocess
        context = runpy.run_path(str(CHECK.with_name("selftest_context.py")))
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for name in ("verify.check", "verify:check", "verify+check", "verify-check"):
                with self.subTest(name=name):
                    suite = ('holds() { shift; "$@"; }\n' + name + '() {\n'
                             '  holds "value" test "$1" = ok\n}\n' + name + ' ok\n')
                    def inventory(body, code):
                        script.write_text(body)
                        self.assertEqual(subprocess.run(['bash', '-e', str(script)]).returncode, code)
                        return ways["cases_of"](work)
                    full = suite + name + ' bad\n'
                    self.assertTrue(list(ways["uncovered_cases"](inventory(full, 1), inventory(suite, 0))))
                    self.assertEqual(len(list(context["assertion_sites"](full.split("\n", 1)[1], paths=True))), 2)

    def test_unsupported_function_name_is_not_a_top_level_assertion(self):
        context = runpy.run_path(str(CHECK.with_name("selftest_context.py")))
        for header in ('verify@check() {', 'function verify@check {'):
            with self.assertRaisesRegex(ValueError, "function declaration"):
                list(context["assertion_sites"](header + '\n  holds "value" true\n}\n'))

    def test_helper_binding_follows_the_call(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            prefix = 'holds() { shift; "$@"; }\nvalid() { false; }\n'
            replacement = 'valid() { true; }\n'
            for wrapper, call in [
                    ('', 'holds "result" valid\n'),
                    ('predicate() { valid; }\n', 'holds "result" predicate\n'),
                    ('verify() {\n  holds "result" valid\n}\n', 'verify\n')]:
                def cases(body, code):
                    script.write_text(prefix + wrapper + body)
                    self.assertEqual(subprocess.run(['bash', '-e', str(script)]).returncode, code)
                    return ways["cases_of"](work)
                with self.subTest(call=call):
                    old = cases(call + replacement, 1)
                    self.assertTrue(old)
                    self.assertEqual(old, cases('# explanation\n' + call + replacement, 1))
                    self.assertTrue(list(ways["uncovered_cases"](old, cases(replacement + call, 0))))
                    def guarded(condition):
                        return 'if ' + condition + '; then\n' + replacement + 'fi\n' + call
                    self.assertTrue(list(ways["uncovered_cases"](
                        cases(guarded("false"), 1), cases(guarded("true"), 0))))

    def test_conditional_helper_and_its_guard_cannot_be_removed(self):
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, condition="true"):
                script.write_text('verify() {\n  holds "result" ' + condition + '\n}\n' + body)
                return ways["cases_of"](work)
            for separator in (" && ", " \\\n  || "):
                call = "ready" + separator + "verify\n"
                old = cases(call)
                self.assertTrue(old)
                for other in (cases(""), cases(call, "false"), cases(call.replace("ready", "busy"))):
                    self.assertTrue(list(ways["uncovered_cases"](old, other)))

    def test_nested_inline_checks_remain_bound_to_the_wrapper(self):
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def inventory(predicate):
                script.write_text('leaf() {\n  true && holds "inner" ' + predicate +
                                  '\n}\nouter() {\n  true; leaf\n}\nouter\n')
                return ways["cases_of"](work)
            before = inventory("false")
            self.assertTrue(before)
            self.assertTrue(list(ways["uncovered_cases"](before, inventory("true"))))

    def test_old_compact_loop_keeps_its_checked_iterations(self):
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            helper = 'attempt() {\n  holds "result" test -e "$1"\n}\n'
            def cases(body):
                script.write_text(helper + body)
                return ways["cases_of"](work)
            old = cases('for item in a b c; do attempt out; done\n')
            current = cases('for item in a b c; do\n  attempt out\ndone\n')
            self.assertTrue(old)
            self.assertEqual(old, current)
            self.assertTrue(list(ways["uncovered_cases"](
                old, cases('for item in a b; do attempt out; done\n'))))

    def test_checks_that_stop_the_shell_by_signal(self):
        import signal
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text, status):
                script.write_text(text + "true\n")
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, status, actual.stderr)
                return ways["cases_of"](work)
            empty = cases("", 0)
            for stop in ("kill -TERM $$", 'builtin kill -s TERM "$$"', 'k"ill" $$',
                         '/bin/kill -TERM "$$"', 'command kill $$'):
                with self.subTest(stop=stop):
                    guarded = cases("test -s /dev/null || " + stop + "\n", -signal.SIGTERM)
                    self.assertNotEqual(guarded, empty)

    def test_prior_status_can_flow_through_helpers(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(test, status):
                script.write_text("finish() { " + termination + "; }\n" +
                                  "wrap() { finish; }\ntrue\n" + test + "\n" + call + "\n")
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, status, actual.stderr)
                return ways["cases_of"](work)
            for termination in ("exit", "return", "exit >/dev/null", "builtin return", 'ex"it"'):
                for call in ("finish", "wrap", "wrap || exit 1"):
                    with self.subTest(termination=termination, call=call):
                        self.assertTrue(list(ways["uncovered_cases"](
                            cases("test -s /dev/null", 1), cases("", 0))))

    def test_reporting_helper_keeps_its_own_predicates(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(test, status):
                script.write_text('assertion_passed() {\n  ' + test +
                                  '\n  echo "ok    $1"\n}\n' + call + '\n')
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, status, actual.stderr)
                return ways["cases_of"](work)
            for call in ('assertion_passed "one"',
                         'report() {\n  assertion_passed "$1"\n}\nreport "one"'):
                with self.subTest(call=call):
                    self.assertTrue(list(ways["uncovered_cases"](
                        cases("test 1 = 2 || exit 1", 1), cases(":", 0))))

    def test_computed_status_preserves_the_previous_check(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(test, status):
                script.write_text("true\n" + test + "\n" + command + "\n")
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, status, actual.stderr)
                return ways["cases_of"](work)
            for verb in ("exit", "builtin exit", "command exit"):
                for value in ("$(( $? ))", '"$(( 0 + $? ))"', "$(( ${?} * 1 ))"):
                    command = verb + " " + value
                    with self.subTest(command=command):
                        self.assertTrue(list(ways["uncovered_cases"](
                            cases("test 1 = 2", 1), cases("", 0))))

    def test_implicit_exit_status_survives_descriptor_changes(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(test, status):
                script.write_text("true\n" + test + "\n" + command + "\n")
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, status, actual.stderr)
                return ways["cases_of"](work)
            for verb in ("exit", "builtin exit", "command exit", 'ex"it"', "builtin e'xi't", r"ex\it"):
                for suffix in ("", ">/dev/null", "2>&1", "< /dev/null", "3>&-",
                               '2> "/dev/null" </dev/null', "-- >/dev/null"):
                    command = verb + " " + suffix
                    with self.subTest(command=command):
                        self.assertTrue(list(ways["uncovered_cases"](
                            cases("test 1 = 2", 1), cases("", 0))))

    def test_successful_early_exit_cannot_hide_a_later_failure(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(jump):
                script.write_text(start + jump + "\n test -s /dev/null || exit 1\n" + end)
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, 0 if jump else 1, actual.stderr)
                return ways["cases_of"](work)
            for start, end in (("", ""), ("(\n", ")\n"), ("{\n", "}\n"),
                               ("(\n", ") || exit 1\ntrue\n")):
                before = cases("")
                for jump in ("exit 0", "builtin exit 0", "true && exit 0", "exec true"):
                    with self.subTest(start=start, jump=jump):
                        self.assertTrue(list(ways["uncovered_cases"](before, cases(jump))))

    def test_loop_transfers_cannot_skip_a_standalone_failure(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(jump):
                script.write_text("i=0\n" + loop + "\n i=1\n " + jump +
                                  "\n test -s /dev/null || exit 1\ndone\ntrue\n")
                result = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(result.returncode, 0 if jump else 1, result.stderr)
                return ways["cases_of"](work)
            for loop in ("while [ $i = 0 ]; do", "until [ $i = 1 ]; do", "for x in a b; do"):
                before = cases("")
                for jump in ("break", "continue", "if true; then break; fi"):
                    with self.subTest(loop=loop, jump=jump):
                        self.assertTrue(list(ways["uncovered_cases"](before, cases(jump))))

    def test_redirected_failure_helpers_keep_their_guards(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(body, status):
                script.write_text('fail_setup() { exit 1; }\n' + body + '\ntrue\n')
                actual = subprocess.run(["bash", str(script)], capture_output=True, timeout=5)
                self.assertEqual(actual.returncode, status)
                return ways["cases_of"](work)
            empty = cases("", 0)
            for prefix in ("", "2>/dev/null ", "X=y </dev/null ", '2> "/dev/null" X=y ',
                           "3>&2 2>&3 ", "X=y 2>/dev/null Z=t "):
                with self.subTest(prefix=prefix):
                    call = prefix + "fail_setup empty"
                    failed = cases("test -s /dev/null || " + call, 1)
                    self.assertTrue(list(ways["uncovered_cases"](failed, empty)))
                    passed = cases("test -c /dev/null || " + call, 0)
                    self.assertTrue(list(ways["uncovered_cases"](failed, passed)))

    def test_redirected_checks_cannot_disappear(self):
        import subprocess
        with tempfile.TemporaryDirectory() as work:
            script = Path(work, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            Path(work, "seed").touch()
            for prefix in (">out", "2>>out", "<seed", "X=ok >out", "3>out X=ok <seed",
                           "true && >out", ">out \\\n  "):
                with self.subTest(prefix=prefix):
                    source = 'holds "first" true\n' + prefix + ' "holds" second false\n'
                    script.write_text(source)
                    run = subprocess.run(["bash", "-c", 'holds() { shift; "$@"; }\n' + source],
                                         cwd=work, timeout=5)
                    self.assertEqual(run.returncode, 1)
                    with self.assertRaises(ValueError):
                        ways["cases_of"](work)
            # A filename or argument that happens to be a check is only data.
            script.write_text('>holds printf "%s" holds\nholds "real" true\n')
            self.assertEqual(list(ways["cases_of"](work)), ["real"])

    def test_inline_check_cannot_vanish_from_inventory(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            for op in ("&&", "||", ";"):
                script.write_text('holds "first" true\ntrue ' + op + ' holds second false\n')
                with self.subTest(op=op), self.assertRaises(ValueError):
                    ways["cases_of"](tmp)

    def test_predicate_file_effects_survive_reordering(self):
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            reader = 'holds "reader" test ! -f out\n'
            for command in ("touch out", "cp seed out", "mkdir other", "touch other"):
                with self.subTest(command=command):
                    writer = 'holds "write" ' + command + '\n'
                    def trial(pair):
                        # Keep the terminal command constant to isolate file dependencies.
                        pair += "true\n"
                        script.write_text(pair)
                        with tempfile.TemporaryDirectory() as folder:
                            run = subprocess.run(["bash", "-pc", 'holds() { shift; "$@" || exit 1; }\n'
                                                  + 'touch seed\n' + pair], cwd=folder, timeout=5)
                        return run.returncode, ways["cases_of"](tmp)
                    first, before = trial(writer + reader)
                    last, after = trial(reader + writer)
                    self.assertEqual((first, last), (int(command.endswith(" out")), 0))
                    self.assertEqual("reader" in ways["uncovered_cases"](before, after), first == 1)

    def test_assertions_can_write_inputs_for_later_checks(self):
        import subprocess
        fixtures = (CHECK.parents[1] / "templates/review/lib/selftest.sh").read_text()
        helpers = "".join(fixtures[fixtures.index(name + "() {"):].split("\n}", 1)[0] + "\n}\n"
                          for name in ("assertion_passed", "holds"))
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            prefix = helpers + 'FAILURES=0\nvalue=ok\ncollect() { printf -v "$1" %s bad; }\n'
            reader = 'holds "reader" test "$value" = ok\n'
            for command in ("printf -v value %s bad", "builtin printf -vvalue %s bad",
                            "read value <<<bad", "collect value", "printf -v other %s bad"):
                with self.subTest(command=command):
                    writer = 'holds "write" ' + command + '\n'
                    def trial(pair):
                        script.write_text(prefix + pair + 'exit "$FAILURES"\n')
                        result = subprocess.run(["bash", str(script)], env=dict(os.environ, WORK=tmp),
                                                capture_output=True, timeout=5)
                        return result.returncode, ways["cases_of"](tmp)
                    first, before = trial(writer + reader)
                    last, after = trial(reader + writer)
                    changed = "other" not in command
                    self.assertEqual((first, last), (int(changed), 0))
                    self.assertEqual("reader" in ways["uncovered_cases"](before, after), changed)

    def test_helper_output_depends_on_actual_arguments(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for write in ('printf -v "$1" %s bad', 'read "$1" <log', 'printf -v"$1" %s bad'):
                start = ('value=ok\ntarget=value\ncollect() { ' + write + '; }\n'
                         'outer() { collect "$1"; }\n')
                end = 'holds "fresh" test "$value" = ok\n'
                default = cases(start + end)
                for call in ('collect value', 'true && collect value', 'outer value',
                             'collect "$target"', 'collect <log value', 'collect other', 'echo collect value'):
                    with self.subTest(call=call, write=write):
                        original = cases(start + call + "\n" + end)
                        self.assertEqual(list(ways["uncovered_cases"](original, default)),
                                         [] if call in ("collect other", "echo collect value") else ["fresh"])

    def test_helper_result_cannot_be_replaced_by_a_passing_default(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for write in ("value=$(probe)", "printf -v value %s bad", "read value <log"):
                start = "value=ok\ncollect() { " + write + "; }\nouter() { collect; }\n"
                end = 'holds "fresh" test "$value" = ok\n'
                default = cases(start + end)
                for call in ("collect", "true && collect", "outer", "if true; then collect; fi",
                             "<file collect", "echo collect"):
                    with self.subTest(call=call, write=write):
                        original = cases(start + call + "\n" + end)
                        self.assertEqual(list(ways["uncovered_cases"](original, default)),
                                         [] if call == "echo collect" else ["fresh"])


class MixedReaderPlan(unittest.TestCase):
    def test_text_presence_does_not_hide_shell_content(self):
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
            lib = Path(tmp, "templates/review/lib")
            lib.mkdir(parents=True)
            (lib / "sample.sh").write_text("clean")
            shell = "one source of names"
            text = ways["TEXT_WAY"]
            faults = {key: (key, "sample.sh", "clean", "broken") for key in (text, shell)}
            shared, calls = set(), []
            def references(root, faults, presence):
                presence.add("update.sh")
                return ways["shell_inputs"](root, shell)
            def record(command, names, *args):
                calls.extend((name, bool(args)) for name in names)
                return 0
            prove = ways["prove"]
            with patch.dict(prove.__globals__, reference_inputs=references, run_candidate=record):
                for value in ("one", "two"):
                    Path(tmp, "update.sh").write_text(value)
                    self.assertFalse(prove(tmp, faults, shared=shared))
            self.assertCountEqual(calls, [(way, probe) for way in (text, shell, shell)
                                          for probe in (False, True)])

    def test_changed_argument_vector_cannot_hide_a_write(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)
            def cases(text):
                script.write_text(text)
                return ways["cases_of"](tmp)
            for change in ("shift", "shift 1", "set -- value"):
                start = 'value=ok\ncollect() { ' + change + '; printf -v "$1" %s bad; }\n'
                end = 'holds "fresh" test "$value" = ok\n'
                with self.subTest(change=change):
                    before = cases(start + 'collect other value\n' + end)
                    self.assertEqual(list(ways["uncovered_cases"](before, cases(start+end))), ["fresh"])

    def test_changed_command_discovery_prevents_shared_mutation_credit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "candidate.py")
            path.write_text(SOURCE.replace("def command_spans(text):",
                                          'def command_spans(text):\n    yield "example.sh --new"'))
            self.assertIsNone(ways["changed_ways"](CHECK, path, ways["WAYS"], sharing=True))

    def test_no_github_calls_requires_readable_evidence(self):
        import subprocess
        source = (CHECK.parents[1] / "templates/review/lib/selftest.sh").read_text()
        helpers = source[source.index("no_match() {"):source.index("jq_true() {")]
        helpers += next(line for line in source.splitlines() if line.startswith("gh_not_called()"))
        with tempfile.TemporaryDirectory() as work:
            log = Path(work, "calls")
            def absent(pattern):
                return subprocess.run(["bash", "-c", helpers + '\ngh_not_called "$1"', "test", pattern],
                                      env=dict(os.environ, GH_STATE=work), capture_output=True).returncode == 0
            self.assertFalse(absent("pr merge"))
            log.touch()
            self.assertTrue(absent(""))
            log.write_text("pr view\n")
            self.assertFalse(absent(""))
            self.assertTrue(absent("pr merge"))
            log.write_text("pr merge 4\n")
            self.assertFalse(absent("pr merge"))
            log.unlink()
            log.mkdir()
            self.assertFalse(absent("pr merge"))

    def test_repository_check_requires_the_call_log(self):
        import subprocess
        source = (CHECK.parents[1] / "templates/review/lib/selftest.sh").read_text()
        start = source.index("gh_calls_name_repository()")
        check = source[start:source.index("printed()", start)] + "gh_calls_name_repository"
        with tempfile.TemporaryDirectory() as work:
            for calls, expected in ((None, False), ("pr view", False), ("api user", False),
                                    ("pr list --repo owner/repo\napi repos/owner/repo/pulls", True)):
                if calls is not None:
                    Path(work, "calls").write_text(calls + "\n")
                result = subprocess.run(["bash", "-c", check], env=dict(os.environ, GH_STATE=work),
                                        capture_output=True)
                self.assertEqual(result.returncode == 0, expected, result.stderr)

    def test_changed_discovery_repeats_only_text_but_shares_no_mutations(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            (root / "tools" / CHECK.name).write_text(SOURCE.replace(
                "def command_spans(text):", 'def command_spans(text):\n    yield "example.sh --new"'))
            controls, sharing = [], []
            def observe(tree, faults, check, progress, phase, shared, separate, *args):
                sharing.append(shared is not None)
                return []
            def candidate(cmd, names, **kwargs):
                controls.append(names)
                return 0
            with patch.dict(gate.__globals__, cases_of=lambda *_: {}, prove=observe,
                            try_all=lambda *_: [], run_candidate=candidate):
                self.assertFalse(gate(str(root)))
            self.assertEqual(controls, [[ways["TEXT_WAY"]]])
            self.assertEqual(sharing, [False, False])

    def test_isolated_edit_preserves_only_proven_reader_sharing(self):
        from shutil import copytree, ignore_patterns

        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            source = SOURCE.replace("def no_review(world):", "def no_review(world):\n    print(1)")
            header = "def texts_name_what_is_there(world):"
            for addition, reusable in (("print(1)", True), ('print(Path("marker").read_text())', False)):
                with self.subTest(addition=addition):
                    (root / "tools" / CHECK.name).write_text(source.replace(header, header+"\n    "+addition))
                    attempts = []
                    def observe(tree, faults, check, progress, phase, shared, separate, *args):
                        attempts.append(shared is not None and ways["TEXT_WAY"] not in separate)
                        return []
                    with patch.dict(gate.__globals__, cases_of=lambda *_: {}, prove=observe,
                                    try_all=lambda *_: [], run_candidate=lambda *a, **k: 0):
                        self.assertFalse(gate(str(root)))
                    self.assertEqual(attempts, [reusable, reusable])


if __name__ == '__main__':
    unittest.main()
