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


def copy_gate_inputs(root):
    # A symlink deliberately invalidates sharing. Use a real checkout
    # so the spelling change is the only difference being measured.
    import shutil
    shutil.copytree(CHECK.parents[1] / "templates", root / "templates")
    shutil.copytree(CHECK.parent / "stand-ins", root / "tools/stand-ins")
    for name in ("check_workers.py", "faults.py"):
        shutil.copy2(CHECK.parent / name, root / "tools" / name)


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


class FixtureSelection(unittest.TestCase):
    def plan(self, before, after):
        with tempfile.TemporaryDirectory() as tmp:
            old, new = Path(tmp, "old"), Path(tmp, "new")
            old.write_text(before)
            new.write_text(after)
            return ways["changed_ways"](old, new, ways["WAYS"], sharing=True)

    def test_unchanged_setup_does_not_spread_a_local_observation(self):
        def append(text):
            return SOURCE.replace("    whole(world)\n\n\ndef update_after", "    whole(world)\n    " + text + "\n\n\ndef update_after")
        for statement in ('assert world is not None', 'assert code is not None',
                          'world.git("status", "--porcelain")', 'assert False, "local failure"'):
            with self.subTest(statement=statement):
                # update_after calls update, so both scenarios must run.
                self.assertEqual(self.plan(SOURCE, append(statement)),
                                 ["an update of the standards", "an update after a task"])
        for statement in ('assert world.merge()', 'assert code is not None, world.merge()',
                          'world.git("config", "--global", "x.y", "true")', 'assert (code := 1)'):
            with self.subTest(statement=statement):
                self.assertIsNone(self.plan(SOURCE, append(statement)))

    def test_read_only_project_commands_repeat_only_their_own_scenario(self):
        intro = "def failed_qa(world):"
        for command in ('world.git("rev-parse", "HEAD")', 'world.shell("git ls-files")'):
            revised = SOURCE.replace(intro, intro + "\n    " + command)
            with self.subTest(command=command):
                self.assertEqual(self.plan(SOURCE, revised), ["stops: failed /qa"])
        for command in ('world.git("config", "--global", "x.y", "true")',
                        'world.shell("git ls-files > /tmp/other")'):
            self.assertIsNone(self.plan(SOURCE, SOURCE.replace(intro, intro + "\n    " + command)))

    def test_inspection_cannot_replace_or_reorder_a_required_step(self):
        import ast
        inspect = runpy.run_path(str(CHECK.with_name("check_reach.py")))["inspections_added"]
        def scenario(*lines):
            return ast.parse("def check(world):\n    " + "\n    ".join(lines)).body[0]
        read = 'world.git("rev-parse", "HEAD")'
        other = 'world.shell("git ls-files")'
        verify = 'assert world.files()'
        before = scenario(read, verify)
        self.assertTrue(inspect(before, scenario(other, read, verify)))
        self.assertFalse(inspect(before, scenario(other, other, verify)))
        self.assertFalse(inspect(before, scenario(other, verify, read)))
        self.assertFalse(inspect(before, scenario(read, 'world.shell("git ls-files >out")', verify)))

    def test_read_only_assertions_are_local_and_may_fail(self):
        intro = "def failed_qa(world):"
        for check in ('assert world.git("rev-parse","HEAD")',
                      'assert world.git("status","--porcelain") == ""',
                      'assert "src" in world.git("ls-files")'):
            self.assertEqual(self.plan(SOURCE, SOURCE.replace(intro, intro + "\n    " + check)),
                             ["stops: failed /qa"])
        for check in ('assert world.git("reset")', 'assert world.git("ls-files"), world.merge()',
                      'assert world.git("ls-files") == world.merge()'):
            self.assertIsNone(self.plan(SOURCE, SOURCE.replace(intro, intro + "\n    " + check)))

    def test_local_binding_does_not_read_changed_helper(self):
        old = SOURCE.replace("def failed_qa(world):",
            "def score():\n    return 1\n\ndef failed_qa(world):\n    assert score() == 1")
        old = old.replace("def no_review(world):",
            "def no_review(world):\n    score = 1\n    assert score == 1")
        new = old.replace("def score():\n    return 1", "def score():\n    return 2")
        for plan in (self.plan, Repeat().plan):
            self.assertEqual(plan(old, new), ["stops: failed /qa"])

    def test_description_and_inspection_keep_original_checks(self):
        import ast
        from observe_checks import documentation_only
        intro = "def failed_qa(world):"
        extra = '\n    "check QA"\n    world.git("ls-files")'
        changed = SOURCE.replace(intro, intro + extra)
        self.assertEqual(self.plan(SOURCE, changed), ["stops: failed /qa"])
        old = intro + "\n    assert world.ready"
        new = intro + extra + "\n    assert world.ready"
        self.assertTrue(documentation_only(ast.parse(old), ast.parse(new), "failed_qa"))
        for bad in (new.replace("ls-files", "reset"), new.replace("assert world.ready", "pass"),
                    new + "\ndef other(): pass"):
            self.assertFalse(documentation_only(ast.parse(old), ast.parse(bad), "failed_qa"))

    def test_description_must_not_control_or_replace_a_check(self):
        import ast
        from observe_checks import documentation_only
        for line, allowed in (("assert world.ready", True), ("assert check.__doc__", False)):
            old = 'def check(world):\n    "ready"\n    ' + line
            new = old.replace('"ready"', '"updated"')
            self.assertEqual(documentation_only(ast.parse(old), ast.parse(new), "check"), allowed)
            self.assertFalse(documentation_only(ast.parse(old), ast.parse(new.replace(line, "pass")), "check"))

    def test_project_fixture_changes_follow_direct_and_generated_scenarios(self):
        changed = SOURCE.replace('"FULL_REVIEW_AFTER": "1"', '"FULL_REVIEW_AFTER": "2"')
        expected = [name for name in ways["WAYS"] if name.startswith("the level ")
                    or name == "other settings"]
        self.assertEqual(len(expected), 9)
        for before, after in ((SOURCE, changed), (changed, SOURCE)):
            self.assertEqual(self.plan(before, after), expected)

    def test_shared_runner_reads_the_same_fixture(self):
        old = SOURCE.replace("def try_way(standards, folder, name):",
                             "def try_way(standards, folder, name):\n    print(SETTINGS)")
        new = old.replace('"FULL_REVIEW_AFTER": "1"', '"FULL_REVIEW_AFTER": "2"')
        with patch.object(Path, "read_text", return_value=old):
            self.assertIsNone(self.plan(old, new))

    def test_fixture_table_cannot_authorize_another_reader_or_executable_value(self):
        for extra in ("    print(SETTINGS)", "    alias = SETTINGS", "    SETTINGS.clear()"):
            old = SOURCE.replace("def records_stay(world):", "def records_stay(world):\n" + extra)
            new = old.replace('"FULL_REVIEW_AFTER": "1"', '"FULL_REVIEW_AFTER": "2"')
            self.assertIsNone(self.plan(old, new))
        for value in ('str(2)', '"$(cmd)"', '"1\\nSECOND=value"'):
            changed = SOURCE.replace('"FULL_REVIEW_AFTER": "1"', '"FULL_REVIEW_AFTER": ' + value)
            self.assertIsNone(self.plan(SOURCE, changed))

    def revise(self, source, name, value='"revised\\n"'):
        i = source.index("def " + name + "(world):")
        j = source.index("\n\n", i)
        old = source[i:j]
        new = old.replace('"two\\n"', value, 1)
        self.assertNotEqual(old, new)
        return source[:i] + new + source[j:]

    def test_only_affected_callbacks_repeat_for_private_data(self):
        changed = self.revise(SOURCE, "red_gate")
        self.assertEqual(self.plan(SOURCE, changed), ["stops: a red check"])
        both = self.revise(changed, "failed_qa")
        self.assertEqual(self.plan(SOURCE, both), ["stops: a red check", "stops: failed /qa"])
        self.assertEqual(self.plan(both, SOURCE), ["stops: a red check", "stops: failed /qa"])

    def test_existing_scenarios_with_new_local_inputs(self):
        for old, new, label in (
                ('ASK_AFTER_RUNS="99"', 'ASK_AFTER_RUNS="42"', "stops: a setting by hand"),
                ('"what": "it does not open"', '"what": "the player hangs"', "stops: failed /qa"),
                ('"other/x.txt", "x\\n"', '"other/x.txt", "changed\\n"', "stops: another task's file")):
            with self.subTest(label=label):
                self.assertEqual(SOURCE.count(old), 1)
                revised = SOURCE.replace(old, new)
                self.assertEqual(self.plan(SOURCE, revised), [label])
                self.assertEqual(self.plan(revised, SOURCE), [label])

    def test_changed_command_or_destination_keeps_the_complete_comparison(self):
        for revised in (SOURCE.replace('ASK_AFTER_RUNS="99"', 'ASK_AFTER_RUNS="$(echo 2)"'),
                        SOURCE.replace('"other/x.txt"', '"../other/x.txt"'),
                        SOURCE.replace('"what": "it does not open"', '"what": world.shell("ls")')):
            self.assertNotEqual(SOURCE, revised)
            self.assertIsNone(self.plan(SOURCE, revised))

    def test_private_data_with_unchanged_local_commands(self):
        both = self.revise(self.revise(SOURCE, "past_the_loop"), "other_work")
        self.assertEqual(self.plan(SOURCE, both), ["stops: past the loop", "stops: not what was asked"])
        for unsafe in (both.replace('"-qam", "past the loop"', '"-qam", "different"'),
                       both.replace('world.root, "asked.json"', 'world.root, "../shared"')):
            self.assertIsNone(self.plan(SOURCE, unsafe))

    def test_installed_dispatch_is_not_an_independent_case(self):
        for call in ('WAYS["stops: a red check"](world)', 'try_way(world.lib, world.root, "stops: a red check")'):
            installed = SOURCE.replace("def failed_qa(world):", "def failed_qa(world):\n    " + call)
            read = Path.read_text
            with self.subTest(call=call), patch.object(Path, "read_text",
                    lambda p, *a, **k: installed if p.resolve() == CHECK else read(p, *a, **k)):
                self.assertIsNone(self.plan(installed, self.revise(installed, "red_gate")))

    def test_installed_module_cannot_hide_dispatch_outside_functions(self):
        for alias, call in (
                ("replay = try_way", "replay"),
                ("class Runner:\n    replay = staticmethod(try_way)", "Runner.replay")):
            installed = SOURCE.replace("def check_workers()", alias + "\n\ndef check_workers()").replace(
                "def failed_qa(world):",
                'def failed_qa(world):\n    ' + call + '(world.lib, world.root, "stops: a red check")')
            self.assertIn(alias, installed)
            read = Path.read_text
            with self.subTest(alias=alias), patch.object(Path, "read_text",
                    lambda p, *a, **k: installed if p.resolve() == CHECK else read(p, *a, **k)):
                self.assertIsNone(self.plan(installed, self.revise(installed, "red_gate")))

    def test_alias_can_make_an_unedited_scenario_depend_on_a_changed_one(self):
        old = SOURCE.replace("WITH_EVERY_FILE =", "registered = WAYS\nWITH_EVERY_FILE =").replace(
            "def failed_qa(world):",
            'def failed_qa(world):\n    registered["stops: a red check"](world)')
        self.assertIsNone(self.plan(old, self.revise(old, "red_gate")))

    def test_edit_must_keep_a_text_value(self):
        self.assertIsNone(self.plan(SOURCE, self.revise(SOURCE, "red_gate", "None")))

    def test_indirect_dispatch_and_rebound_writer_are_shared(self):
        for old in (
            SOURCE.replace("def check_workers()", "replay = try_way\n\ndef check_workers()").replace(
                "def failed_qa(world):",
                'def failed_qa(world):\n    replay(world.lib, world.root, "stops: a red check")'),
            SOURCE.replace("def line_with(", """history = []
original_write = write
def traced(path, text):
    history.append(text)
    original_write(path, text)
write = traced

def line_with(""").replace("def failed_qa(world):",
                           'def failed_qa(world):\n    assert "revised\\n" not in history')):
            with self.subTest(alias="replay" in old):
                self.assertIsNone(self.plan(old, self.revise(old, "red_gate")))

    def test_edit_cannot_reclassify_another_operation(self):
        edited = self.revise(SOURCE, "no_review")
        for change in (edited.replace('"src/app.txt", "revised', '"../shared", "revised'),
                       edited.replace('"revised\\n"', 'world.origin'),
                       edited.replace('"revised\\n"', '""'),
                       edited.replace('"revised\\n"', '"revised\\n", executable=True'),
                       edited.replace('"revised\\n"', '"revised\\n"); world.shell("true"')):
            self.assertIsNone(self.plan(SOURCE, change))

    def test_a_shared_world_or_writer_cannot_borrow_the_fixture_rule(self):
        for old in (SOURCE.replace("def no_review(world):", "def no_review(world):\n    world = other"),
                    SOURCE.replace("def put(self, path, text, executable=False):",
                                   "def put(self, path, text, executable=False):\n        print(text)"),
                    SOURCE.replace("def write(path, text):", "def write(path, text):\n    print(text)")):
            self.assertIsNone(self.plan(old, self.revise(old, "no_review")))


class StackIntegration(unittest.TestCase):
    def setUp(self):
        self.driver = runpy.run_path(str(CHECK.with_name("integration_gate.py")))
        self.edits = [({f"file{i}"}, {f"effect{i}"}) for i in range(9)]

    def tips(self):
        return [r.stop for r in self.driver["integration_batches"](self.edits)]

    def test_one_run_for_nine_independent_edits(self):
        self.assertEqual(self.tips(), [9])

    def test_keep_both_sides_of_a_collision(self):
        for files, effects in [({"file2"}, {"other"}), ({"other"}, {"effect2"})]:
            self.edits[5] = (files, effects)
            self.assertEqual(self.tips(), [5, 9])

    def test_unknowns_and_changed_checkers_preserve_neighbouring_batches(self):
        for files, effects in [({"tools/faults.py"}, {"fresh"}), ({"other"}, None), (set(), set())]:
            self.edits[4] = (files, effects)
            self.assertEqual(self.tips(), [4, 5, 9])

    def test_later_report_cannot_explain_earlier_loss(self):
        with tempfile.TemporaryDirectory() as folder:
            def fixture(name, text):
                root = Path(folder, name)
                lib = root / "templates/review/lib"
                lib.mkdir(parents=True)
                (lib / "selftest.sh").write_text(text)
                return root
            text = 'check "original" true\n'
            before, middle, tip = fixture("before", text), fixture("middle", ""), fixture("tip", text)
            def problems(base, target, report):
                messages = []
                unknown = self.driver["check_transition"](
                    base, target, report, messages, ways["USER_ASKS"], ways["asks_of_user"],
                    ways["cases_of"], ways["lost_cases"], ways["says_why"])
                self.assertFalse(unknown)
                return messages
            self.assertFalse(problems(before, tip, ""))
            self.assertTrue(problems(before, middle, ""))
            self.assertFalse(problems(middle, tip, "original — superseded by another case"))
            self.assertTrue(problems(before, middle, "original — superseded by another case"))
            renamed = fixture("renamed", text.replace("original", "replacement"))
            self.assertFalse(problems(before, renamed, "original — renamed for clarity"))


class SiblingResults(unittest.TestCase):
    def test_only_standalone_unit_edits_can_share_project_probes(self):
        check = ways["only_unit_tests_changed"]
        with tempfile.TemporaryDirectory() as work:
            a, b = Path(work) / "old", Path(work) / "new"
            for root in (a, b):
                (root / "tools").mkdir(parents=True)
                (root / "tools/test_widget.py").write_text(root.name)
                (root / "tools/worker.py").write_text("worker")
                (root / ".claude/skills").mkdir(parents=True)
                (root / ".agents/skills/example").mkdir(parents=True)
                (root / ".claude/skills/example").symlink_to("../../.agents/skills/example")
            self.assertTrue(check(a, b))
            for root in (a, b):
                (root / "alias").symlink_to("tools/test_widget.py")
            self.assertFalse(check(a, b))
            for root in (a, b):
                (root / "alias").unlink()
            (b / "tools/test_widget.py").chmod(0o755)
            self.assertFalse(check(a, b))
            (b / "tools/test_widget.py").chmod((a / "tools/test_widget.py").stat().st_mode)
            (b / "tools/worker.py").write_text("changed")
            self.assertFalse(check(a, b))

    def test_controller_content_only_affects_the_comparison_not_worker_inputs(self):
        check = ways["only_unit_tests_changed"]
        with tempfile.TemporaryDirectory() as work:
            a, b = Path(work) / "old", Path(work) / "new"
            for root in (a, b):
                (root / "tools").mkdir(parents=True)
                (root / "tools/integration_gate.py").write_text(root.name)
            self.assertTrue(check(a, b))
            self.assertNotEqual(ways["snapshot_key"]([a]), ways["snapshot_key"]([b]))
            controller = b / "tools/integration_gate.py"
            controller.unlink()
            self.assertFalse(check(a, b))
            controller.symlink_to(a / "tools/integration_gate.py")
            self.assertFalse(check(a, b))

    def test_project_and_existing_unit_edits_keep_only_reader_identity(self):
        same = ways["trusted_probe_tools"]
        with tempfile.TemporaryDirectory() as work:
            a, b = Path(work, "base"), Path(work, "candidate")
            for root in (a, b):
                (root / "tools").mkdir(parents=True)
                (root / "project").write_text(root.name)
                (root / "tools/test_widget.py").write_text(root.name)
            self.assertFalse(same(a / "tools", b))
            self.assertFalse(ways["only_unit_tests_changed"](a, b))
            self.assertTrue(same(a / "tools", b, ignore_units=True))
            for name in ("test_new.py", "runner.py", "test_widget.py.bak"):
                extra = b / "tools" / name
                extra.write_text("new")
                self.assertFalse(same(a / "tools", b, ignore_units=True))
                extra.unlink()
            path = b / "tools/test_widget.py"
            path.chmod(path.stat().st_mode ^ 0o100)
            self.assertFalse(same(a / "tools", b, ignore_units=True))
            path.unlink()
            path.symlink_to(a / "tools/test_widget.py")
            self.assertFalse(same(a / "tools", b, ignore_units=True))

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

    def test_literal_diagnostic_keeps_unchanged_git_read_local(self):
        old = """def no_review(world):
    output = world.git("status", "--porcelain")
    assert output == ""
def failed_qa(world): pass
WAYS = {"first": no_review, "second": failed_qa}
"""
        new = old.replace('== ""', '== "", "dirty tree"')
        registry = {}
        exec(old, registry)
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp)/"old.py", Path(tmp)/"new.py"
            before.write_text(old)
            for share in (False, True):
                def plan(text):
                    after.write_text(text)
                    return ways["changed_ways"](before, after, registry["WAYS"], sharing=share)
                self.assertEqual(plan(new), ["first"])
                self.assertIsNone(plan(new.replace('"dirty tree"', 'world.merge()')))
                self.assertIsNone(plan(new.replace('"status"', '"reset"')))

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

    @patch.dict(os.environ, {"PYTHONOPTIMIZE": "1"})
    def test_candidate_keeps_assertions_enabled(self):
        name = "stops: failed /qa"
        with tempfile.TemporaryDirectory() as tmp:
            copy_gate_inputs(Path(tmp))
            script = Path(tmp, "tools", CHECK.name)
            command = [sys.executable, str(script), "--standards", str(CHECK.parents[1]),
                       "--only", name]
            header = "def failed_qa(world):"
            assertion = 'assert world.git("rev-parse","HEAD") == "", "unexpected revision"'
            script.write_text(SOURCE.replace(header, header + "\n    " + assertion))
            import subprocess
            run = subprocess.run

            def checked(*args, **kwargs):
                kwargs["stderr"] = subprocess.PIPE
                kwargs["text"] = True
                child = run(*args, **kwargs)
                self.assertIn("AssertionError: unexpected revision", child.stderr)
                return child

            with patch.object(subprocess, "run", side_effect=checked) as child:
                self.assertEqual(ways["run_candidate"](command, [name]), 1)
                child.assert_called_once()

    def test_optimized_baseline_cannot_report_success(self):
        import subprocess
        command = [sys.executable, "-B", "-O", "-c",
                   "import runpy, sys; runpy.run_path(sys.argv[1])['try_way']('.', '.', 'invalid')",
                   str(CHECK)]
        result = subprocess.run(command, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("requires Python assertions", result.stderr)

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

    def test_source_callback_cannot_add_an_override(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, CHECK.name)
            name = ways["STOP_WAY"]
            command = [sys.executable, str(script), "--standards", str(CHECK.parents[1]),
                       "--shell-probe", name]
            script.write_text(SOURCE.replace("def every_stop(world):",
                                             "def every_stop(world, *, active=False):"))
            self.assertEqual(ways["run_candidate"](command, [name]), 1)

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

    def test_driver_directory_across_real_checkouts(self):
        from observe_checks import InputPairs, check_scenario_inputs
        import shutil
        name = "stops: joint failures"
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp).resolve()
            other = root / "tools" / CHECK.name
            other.parent.mkdir()
            shutil.copyfile(CHECK, other)
            alias = root / "linked"
            alias.symlink_to(other.parent, target_is_directory=True)
            scripts = (str(CHECK), str(alias / CHECK.name))
            def compare():
                after = runpy.run_path(str(other))["WAYS"][name]
                check_scenario_inputs(name, ways["WAYS"][name], after, {}, InputPairs(scripts))

            compare()
            for field, value in (("HERE", repr(str(CHECK.parent))),
                                 ("SOURCE_PROBES", 'SOURCE_PROBES | {"unexpected"}')):
                other.write_text(SOURCE + f"\n{field} = {value}\n")
                with self.assertRaisesRegex(SystemExit, "scenario input " + field):
                    compare()

    def test_directory_binding_is_independent_of_global_name(self):
        from observe_checks import InputPairs, check_scenario_inputs
        scripts = ("/original/tools/whole-way.py", "/next/tools/whole-way.py")
        def step(script, directory):
            scope = {"DRIVER_ROOT": directory}
            exec(compile("def step(): return DRIVER_ROOT", script, "exec"), scope)
            return scope["step"]

        before = step(scripts[0], "/original/tools")
        after = step(scripts[1], "/next/tools")
        check_scenario_inputs("step", before, after, {}, InputPairs(scripts))
        with self.assertRaises(SystemExit):
            check_scenario_inputs("step", before, step(scripts[1], "/original/tools"),
                                  {}, InputPairs(scripts))

    def test_driver_directory_follows_only_the_two_observed_scripts(self):
        from observe_checks import InputPairs, check_scenario_inputs
        scripts = ("/original/tools/whole-way.py", "/next/tools/whole-way.py")
        def step(script, folder):
            scope = {"HERE": folder}
            exec(compile("def step(): return HERE", script, "exec"), scope)
            return scope["step"]

        before = step(scripts[0], "/original/tools")
        after = step(scripts[1], "/next/tools")
        check_scenario_inputs("step", before, after, {}, InputPairs(scripts).invocation())
        for wrong in (step(scripts[1], "/original/tools"), step(scripts[1], "/other"),
                      step("/other/whole-way.py", "/next/tools")):
            with self.assertRaises(SystemExit):
                check_scenario_inputs("step", before, wrong, {}, InputPairs(scripts))
        with self.assertRaises(SystemExit):
            check_scenario_inputs("step", before, after, {})

    def test_scenario_reads_unchanged_probe_names(self):
        from observe_checks import check_scenario_inputs
        copy = runpy.run_path(str(CHECK))
        for name, scenario in ways["WAYS"].items():
            with self.subTest(name=name):
                check_scenario_inputs(name, scenario, copy["WAYS"][name], {})

    def test_probe_membership_and_aliases_survive_repeated_calls(self):
        from observe_checks import InputPairs, check_scenario_inputs
        program = "def step(): return 'run' in first and 'skip' not in second"
        left, right = {}, {}
        for scope in (left, right):
            scope["first"] = scope["second"] = {"run"}
            exec(program, scope)
        pairs = InputPairs()
        check_scenario_inputs("step", left["step"], right["step"], {}, pairs)
        right["first"].add("skip")
        with self.assertRaises(SystemExit):
            check_scenario_inputs("step", left["step"], right["step"], {}, pairs.invocation())
        right["first"].remove("skip")
        right["second"] = {"run"}
        with self.assertRaises(SystemExit):
            check_scenario_inputs("step", left["step"], right["step"], {})

    def test_mutable_set_state_cannot_be_inferred_from_its_members(self):
        from observe_checks import check_scenario_inputs
        for expression in ("names.pop()", "'a' in names and names.pop()", "list(names)",
                           "any(names.pop() for _ in (1,))",
                           "'a' in names and any(names.pop() for _ in (1,))",
                           "'a' in names and globals()['names'].pop()",
                           "'a' in names and step.__globals__['names'].pop()", "'a' in names"):
            with self.subTest(expression=expression):
                left, right = {}, {}
                for scope in (left, right):
                    exec("names = {'a', 'b', 'c'}\ndef step(): return " + expression, scope)
                right["names"].add(right["names"].pop())
                if expression == "'a' in names":
                    exec("def step(): return names.pop()", right)
                with self.assertRaises(SystemExit):
                    check_scenario_inputs("step", left["step"], right["step"], {})

    def test_helper_observes_identity_of_caller_literals(self):
        from observe_checks import check_scenario_inputs
        program = """
FLAG = 1000001
def enabled(value): return value is FLAG
def scenario(world):
    if any(enabled(1000001) for _ in (1,)):
        world.append("checked")
"""
        before, same, after = {}, {}, {}
        exec(program, before)
        exec(program, same)
        exec(program.replace("FLAG = 1000001", "FLAG = int('1000001')"), after)
        history = []
        before["scenario"](history)
        after["scenario"](history)
        self.assertEqual(history, ["checked"])
        check_scenario_inputs("sample", before["scenario"], same["scenario"])
        with self.assertRaisesRegex(SystemExit, "sample:"):
            check_scenario_inputs("sample", before["scenario"], after["scenario"])

        # Monitoring replaces enabled with a wrapper. Check the original
        # helper at invocation time, preserving the caller's object graph.
        from observe_checks import InputPairs
        for scope in (same, after):
            helper = scope["enabled"]
            scope["enabled"] = lambda value: helper(value)
            monitored = {"enabled": scope["enabled"]}
            pairs = InputPairs()
            check_scenario_inputs("sample", before["scenario"], scope["scenario"], monitored, pairs)
            def invoke():
                check_scenario_inputs("enabled", before["enabled"], helper, monitored, pairs.invocation())
            if scope is same:
                invoke()
                scope["FLAG"] = int("1000001")
            with self.assertRaisesRegex(SystemExit, "enabled:"):
                invoke()

    def test_lambda_returning_a_constant_preserves_identity(self):
        from observe_checks import check_scenario_inputs
        program = """
FLAG = 1000001
def scenario(world):
    if (lambda: 1000001)() is FLAG:
        world.append("checked")
"""
        before, after = {}, {}
        exec(program, before)
        exec(program.replace("FLAG = 1000001", "FLAG = int('1000001')"), after)
        with self.assertRaisesRegex(SystemExit, "sample:"):
            check_scenario_inputs("sample", before["scenario"], after["scenario"])

    def test_callback_default_cannot_disable_an_assertion(self):
        import shutil
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            observer = Path(tmp, "observe_checks.py")
            shutil.copyfile(CHECK.with_name(observer.name), observer)
            candidate = Path(tmp, "candidate.py")
            step = Path(tmp, "step.sh")
            step.write_text("#!/bin/sh\nexit 0\n")
            step.chmod(0o700)
            source = f"""import subprocess
SHELL_PROBES = TEXT_PROBES = WITH_EVERY_FILE = set()
def goes(step, result): assert result[0] == 0
ACTIVE = True
ENABLED = True
INNER = True
FIRST = []
SECOND = FIRST
NUMBER = 1000
SAME_NUMBER = NUMBER
BLOB = b"shared value"
SAME_BLOB = BLOB
class Policy:
    "enabled"
    enabled = True
    other = True
class Settings(Policy):
    @staticmethod
    def required(): return True
Settings.required.enabled = True
POLICY = {{"enabled": True, "other": 1}}
def needed(): return True
def scenario(world, *, active=ACTIVE):
    done = subprocess.run([{str(step)!r}])
    goes("the step", (done.returncode, ""))
    local_number = 1000
    if (any(INNER for _ in (1,)) and NUMBER is local_number
            and Settings.required.enabled and POLICY["enabled"] is True and next(iter(POLICY)) == "enabled"
            and Policy.__doc__ == "enabled" and FIRST is SECOND
            and NUMBER is SAME_NUMBER and BLOB is SAME_BLOB
            and list(vars(Policy)).index("enabled") < list(vars(Policy)).index("other")
            and active and Settings.enabled and Settings.required() and ENABLED and needed() and any([True])):
        goes("the second check", (done.returncode, ""))
WAYS = {{"sample": scenario}}
def halved(): return []
def main(): WAYS["sample"](None)
if __name__ == "__main__": main()
"""
            Path(tmp, "whole-way.py").write_text(source)
            for version, expected in (
                (source, 0),
                (source.replace("enabled = True\n    other = True", "other = True\n    enabled = True"), 1),
                (source.replace("SAME_NUMBER = NUMBER", "SAME_NUMBER = int(str(NUMBER))"), 1),
                (source.replace("SAME_BLOB = BLOB", "SAME_BLOB = bytes(bytearray(BLOB))"), 1),
                (source.replace("INNER = True", "INNER = False"), 1),
                (source.replace("NUMBER = 1000", "NUMBER = int('1000')"), 1),
                (source.replace("SECOND = FIRST", "SECOND = []"), 1),
                (source.replace('    "enabled"', '    "disabled"'), 1),
                (source.replace("required.enabled = True", "required.enabled = False"), 1),
                (source.replace('"enabled": True', '"enabled": 1'), 1),
                (source.replace('"enabled": True, "other": 1', '"other": 1, "enabled": True'), 1),
                (source.replace("enabled = True", "enabled = False"), 1),
                (source.replace("def required(): return True", "def required(): return False"), 1),
                (source.replace("def scenario", "Settings.enabled = False\ndef scenario"), 1),
                (source.replace("return True", "return False"), 1),
                (source.replace("ACTIVE = True", "ACTIVE = True\nany = lambda items: False"), 1),
                (source.replace("(None)", "(None, active=True)"), 0),
                (source.replace("active=ACTIVE", "active=False"), 1),
                (source.replace("ACTIVE = True", "ACTIVE = False"), 1),
                (source.replace("ENABLED = True", "ENABLED = False"), 1),
                (source.replace("(None)", "(None, active=False)"), 1),
            ):
                candidate.write_text(version)
                result = subprocess.run([sys.executable, "-B", str(observer), str(Path(tmp, "receipt")),
                                         str(candidate)], timeout=15, capture_output=True, text=True)
                self.assertEqual(result.returncode, expected, result.stderr)
                if expected:
                    self.assertIn("sample:", result.stderr)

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
class Broken(Exception): {ways["Broken"].__doc__!r}
NAMES = {ways["NAMES"]!r}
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
            # Exercise the observer itself. Only the first scenario returned.
            original_script = script.read_text()
            script.write_text(original_script.replace(
                "for check in WAYS.values(): check(world)",
                'WAYS["the level pr"](world); raise KeyboardInterrupt'))
            passed = set()
            self.assertNotEqual(ways["run_candidate"](fixture_command(script),
                ["the level off", "the level pr"], passed_controls=passed), 0)
            self.assertEqual(passed, {"the level pr"})

            script.write_text(original_script.replace('level("pr")', 'level("off")'))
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
class Broken(Exception): {ways["Broken"].__doc__!r}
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
        def unknown(path):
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

    def test_failed_reader_repeats_only_its_own_faults(self):
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        faults = runpy.run_path(str(CHECK.with_name("faults.py")))["FAULTS"]
        for unavailable in ways["SOURCE_PROBES"]:
            batches = {}
            def read(folder, way):
                if way == unavailable:
                    raise OSError("inventory unavailable")
                return (way,)
            def probes(root, batch, checker, progress, phase, shared, *args):
                self.assertIsNone(shared)
                self.assertIsNone(progress)
                batches[phase] = set(batch)
                return []
            with self.subTest(unavailable=unavailable), patch.dict(
                    gate.__globals__, cases_of=lambda *_: {}, try_all=lambda *_: [],
                    failed_controls=lambda *args: set(), prove=probes, shell_inputs=read,
                    reference_inputs=lambda folder, faults: read(folder, ways["TEXT_WAY"])):
                failures = gate(root)
                self.assertIn("inventory unavailable", failures[0])
                affected = {key for key, fault in faults.items() if fault[0] == unavailable}
                self.assertTrue(affected)
                self.assertEqual(batches["base faults"], affected)
                self.assertEqual(batches["candidate faults"], set(faults))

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
        def unreadable_target(base, candidate, name):
            if name.startswith("templates/review/lib/"):
                return unavailable()
            return True

        for reader in ("same", "target", "shell_inputs", "reference_inputs", "snapshot_key", "fault_key"):
            replacement = {"same": unreadable_target} if reader == "target" else {reader: unavailable}
            calls = []
            with self.subTest(reader=reader), patch.dict(
                    gate.__globals__, **replacement, cases_of=lambda *_: {},
                    try_all=lambda *args: [], failed_controls=lambda *args: set(),
                    prove=probes, asks_of_user=lambda _: 0):
                failures = gate(root)
                self.assertEqual(calls, ["base faults", "candidate faults"])
                self.assertIn("inventory unavailable", failures[0])
                self.assertEqual(sum("faults failure" in reason for reason in failures), 2)

    def test_changed_fault_cannot_skip_both_batches_on_read_error(self):
        import shutil
        from types import SimpleNamespace
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp, "candidate")
            shutil.copytree(CHECK.parents[1], candidate, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            (candidate / "README.md").write_text("new documentation")
            original = ways["load"]
            seen = []
            def load(path, label):
                module = original(path, label)
                if label in ("mine", "its"):
                    key, fault = next((k, f) for k, f in module.FAULTS.items()
                                      if f[0] not in ways["SOURCE_PROBES"])
                    return SimpleNamespace(FAULTS={key + label: fault})
                return module
            def same(base, change, name):
                if name.startswith("templates/review/lib/"):
                    raise OSError("target unreadable")
                return True
            def probes(root, batch, checker, progress, phase, shared, *args):
                self.assertIsNone(shared)
                self.assertTrue(batch)
                seen.append(phase)
                return [phase + " failure"]
            with patch.dict(gate.__globals__, load=load, same=same, try_all=lambda *_: [],
                            failed_controls=lambda *args: set(), prove=probes):
                failures = gate(str(candidate))
            self.assertEqual(seen, ["base faults", "candidate faults"])
            self.assertTrue(any("target unreadable" in message for message in failures))
            self.assertEqual(sum("faults failure" in message for message in failures), 2)

    def test_invalid_fault_inventory_cannot_approve_a_change(self):
        from types import SimpleNamespace
        gate = ways["gate"]
        original = ways["load"]
        seen = []
        def load(path, label):
            return SimpleNamespace(FAULTS=None) if label == "its" else original(path, label)
        def probes(root, batch, checker, progress, phase, shared, *args):
            seen.append(phase)
            return []
        with patch.dict(gate.__globals__, load=load, try_all=lambda *_: [], prove=probes):
            failures = gate(str(CHECK.parents[1]))
        self.assertEqual(seen, ["base faults"])
        self.assertTrue(any("candidate inventory unavailable" in msg for msg in failures), failures)

    def test_inventory_load_failures_keep_independent_results(self):
        gate = ways["gate"]
        original = ways["load"]
        for missing in ({"mine"}, {"its"}, {"mine", "its"}):
            with self.subTest(missing=missing):
                seen = []
                def load(path, label):
                    if label in missing:
                        raise OSError("unreadable " + label)
                    return original(path, label)
                def scenarios(*args):
                    seen.append("scenarios")
                    return []
                def probes(root, batch, checker, progress, phase, shared, *args):
                    seen.append(phase if batch else "empty")
                    return [phase + " failure"]
                with patch.dict(gate.__globals__, load=load, try_all=scenarios,
                                failed_controls=lambda *args: set(), prove=probes):
                    failures = gate(str(CHECK.parents[1]))
                expected = ["scenarios"]
                for label, phase in (("mine", "base faults"), ("its", "candidate faults")):
                    evidence = "unreadable " + label if label in missing else phase + " failure"
                    self.assertTrue(any(evidence in msg for msg in failures), failures)
                    if label not in missing:
                        expected.append(phase)
                self.assertEqual(seen, expected)

    def test_link_change_cannot_claim_cached_pass(self):
        import shutil
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            shutil.copytree(CHECK.parents[1], root, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            outside = Path(tmp, "external")
            outside.write_text("before")
            (root / "AGENTS.md").unlink()
            (root / "AGENTS.md").symlink_to(outside)
            cache = Path(tmp, "cache")
            cache.mkdir()
            key = ways["snapshot_key"]([str(CHECK.parents[1]), str(root)])
            (cache / ("inputs-" + key)).write_text(key)
            outside.write_text("after")
            seen = []
            def run(tree, names, mode, progress, history):
                seen.append((progress, history))
                return []
            with patch.dict(gate.__globals__, try_all=run, prove=lambda *args: [],
                            failed_controls=lambda *args: set(), asks_of_user=lambda _: 0):
                self.assertFalse(gate(str(root), progress=Path(tmp, "work"), fault_cache=cache))
            self.assertEqual(seen, [(None, None)])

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

    def test_unverified_coverage_stops_before_project_work(self):
        from unittest.mock import Mock
        gate = ways["gate"]
        root = str(CHECK.parents[1])
        run = Mock(side_effect=RuntimeError("project scenarios requested"))
        with tempfile.TemporaryDirectory() as work, patch.dict(
                gate.__globals__, try_all=run, lost_cases=lambda *_: ["multiline shell source"],
                prove=lambda *_: self.fail("no probes for a rejected change")):
            reasons = gate(root, progress=work, fault_cache=work)
            self.assertTrue(any("multiline shell source" in reason for reason in reasons))
            run.assert_not_called()
            self.assertEqual(list(Path(work).iterdir()), [])
            # An explicit full diagnostic must still collect independent failures.
            with self.assertRaisesRegex(RuntimeError, "project scenarios requested"):
                gate(root, full=True)
            run.assert_called_once()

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
            with patch.dict(gate.__globals__, cases_of=lambda path: {"missing": {"check": 1}} if isinstance(path, str) else {}):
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

    def test_failed_local_edit_does_not_duplicate_unrelated_project_probes(self):
        from shutil import copytree, ignore_patterns
        from collections import Counter
        gate = ways["gate"]
        bad = "stops: failed /qa"
        faults = runpy.run_path(str(CHECK.with_name("faults.py")))["FAULTS"]
        independent = {key for key, (name, *_) in faults.items()
                       if name not in ways["SOURCE_PROBES"] and name != bad}
        self.assertTrue(independent)
        with tempfile.TemporaryDirectory() as tmp:
            tree = Path(tmp, "candidate")
            copytree(CHECK.parents[1], tree, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            header = "def failed_qa(world):"
            (tree / "tools" / CHECK.name).write_text(SOURCE.replace(header, header + "\n    print(1)"))
            attempts = Counter()
            def probe(root, batch, *args):
                attempts.update(set(batch) & independent)
                return []
            def run(command, expected, **kwargs):
                return int(bad in expected)
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe, run_candidate=run):
                failures = gate(str(tree))
            self.assertIn("candidate project checks (unfinished checks): " + bad, failures)
            self.assertEqual(attempts, Counter(independent))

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
            unfinished = "candidate project checks (unfinished checks): "
            all_names = ", ".join(sorted(["files", *ways["WAYS"]]))
            self.assertIn(unfinished + all_names, result)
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
            self.assertIn(unfinished + all_names, result)

            def mixed(command, names, *, passed_controls, confirmed, priority):
                confirmed.add(ways["STOP_WAY"])
                passed_controls.update(set(names) - confirmed)
                return 1
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=probe, run_candidate=mixed):
                result = gate(str(root))
            self.assertIn("candidate project checks (confirmed failures): " + ways["STOP_WAY"], result)
            self.assertFalse(any(line.startswith(unfinished) for line in result))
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

    def test_fresh_direct_registration_repeats_only_new_work(self):
        def add(body, label="separate"):
            return SOURCE.replace("WAYS = {", "def new_scenario(world):\n    " + body
                                  + "\n\nWAYS = {\n    " + repr(label) + ": new_scenario,")
        body = 'world.put("src/app.txt", "two\\n")\n    goes("the landing", world.land())'
        self.assertEqual(self.plan(SOURCE, add(body)), ["separate"])
        for candidate in (add(body, "files"), add(body, "other settings"),
                          add('world.shell("touch /tmp/shared-marker")'),
                          add('world.put("../shared", "x")'),
                          add(body).replace('"records stay": records_stay', '"records stay": update'),
                          add(body).replace("'separate':", "'separate': new_scenario, 'separate':")):
            self.assertIsNone(self.plan(SOURCE, candidate))

    def test_new_registration_invalidates_a_reader_of_the_registry_size(self):
        for reader in ["COUNT = len(WAYS)", "class Counts: total = len(WAYS)"]:
            old = SOURCE.replace("WITH_EVERY_FILE = (", reader + "\nWITH_EVERY_FILE = (")
            new = old.replace("WAYS = {", 'def fresh_case(world): pass\nWAYS = {"fresh": fresh_case,')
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
class Broken(Exception): {ways["Broken"].__doc__!r}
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
            # A replacement may change the fixture, path and expected outcome.
            # Both callbacks execute. Only the original must retain all original steps.
            label = "stops: a red check"
            old = "previous red check"
            revised = valid[:valid.index("WAYS = {")] + """
def revised(world):
    world.put("src/other.txt", "changed")
    world.put(".review/gates.sh", GATES % "pass", executable=True)
    goes("the revised landing", world.land())
def goes(message, result): assert result[0] == 0
REVISED_WAYS = {"stops: a red check": "previous red check"}
WAYS = {"stops: a red check": revised, "previous red check": red_gate}
def halved(): return []
def main():
    for name in WAYS:
        WAYS[name](SimpleNamespace(log=[], put=put, merged_files=lambda: [], land=land,
                                   check_work=None, merge=None))
if __name__ == "__main__": main()
"""
            step.write_text("#!/bin/sh\ngrep -q pass " + str(Path(tmp, ".review/gates.sh")) + "\n")
            def paired(program):
                script.write_text(program)
                Path(tmp, "templates/review/lib/land.sh").write_bytes(step.read_bytes())
                return ways["run_candidate"](fixture_command(script), [label, old])
            self.assertEqual(paired(revised), 0)
            fabricated = revised.replace('goes("the revised landing", world.land())',
                                         'world.land(); goes("the revised landing", (0, ""))')
            self.assertNotEqual(paired(fabricated), 0)
            # A request for just the revised control exercises the retained case too.
            isolated = revised.replace("def main():\n    for name in WAYS:",
                                       "def main(): try_all(None, None, False)\n"
                                       "def try_all(root, names, quick):\n    for name in names:")
            script.write_text(isolated)
            only = fixture_command(script) + ["--only", label]
            self.assertEqual(ways["run_candidate"](only, [label]), 0)
            script.write_text(isolated.replace('before_review(world, "a red check:")', 'pass'))
            self.assertNotEqual(ways["run_candidate"](only, [label]), 0)
            # One failing revision cannot erase a green control in the same batch.
            partial = revised.replace("def goes(", "    return [1]\ndef goes(").replace(
                'if __name__ == "__main__": main()', 'if __name__ == "__main__": main(); exit(1)')
            script.write_text(partial)
            passed, failed = set(), set()
            self.assertNotEqual(ways["run_candidate"](fixture_command(script), [label, old],
                                                      passed_controls=passed, confirmed=failed), 0)
            self.assertEqual((passed, failed), ({old}, {label}))
            # When the extra control fails, keep results for unrelated work.
            partial = partial.replace('def main():\n    for name in WAYS:',
                                      'def main(): try_all(None, None, False)\n'
                                      'def try_all(root, names, quick):\n    for name in names:')
            partial = partial.replace('WAYS = {"stops: a red check": revised,',
                                      'WAYS = {"independent": red_gate, "stops: a red check": revised,')
            script.write_text(partial)
            passed, failed = set(), set()
            command = fixture_command(script) + ["--only", old, "--only", "independent"]
            self.assertNotEqual(ways["run_candidate"](command, [old, "independent"],
                                                      passed_controls=passed, confirmed=failed), 0)
            self.assertEqual((passed, failed), ({"independent"}, {old}))
            # A crash in an added control has the same scope as its failed assertion.
            script.write_text(partial.replace("    return [1]", "    raise RuntimeError('control crashed')"))
            passed, failed = set(), set()
            self.assertNotEqual(ways["run_candidate"](command, [old, "independent"],
                                                      passed_controls=passed, confirmed=failed), 0)
            self.assertEqual((passed, failed), ({"independent"}, {old}))
            for bad in (revised.replace("for name in WAYS:", "for name in [next(iter(WAYS))]:"),
                        revised.replace("before_review(world, \"a red check:\")", "pass"),
                        revised.replace('goes("the revised landing", world.land())', 'world.land()'),
                        revised.replace('GATES % "pass"', 'GATES % "fail"')):
                self.assertNotEqual(paired(bad), 0)
            step.write_text("#!/bin/sh\nexit 1\n")
            # A different real application edit must reach the operation.
            current = valid.replace("SimpleNamespace(log=", "SimpleNamespace(project=str(Path(__file__).parent), log=")
            source = Path(tmp, "src/app.txt")
            edited = current.replace('"two\\n"', '"revised\\n"')
            for invalid in (edited.replace('"revised\\n"', '"two\\n" + ""'),
                            edited.replace("path.write_text(text)", "pass"),
                            edited.replace("src/app.txt", "src/other.txt")):
                script.write_text(invalid)
                self.assertNotEqual(verify(), 0)
            source.write_text("original\\n")
            script.write_text(edited.replace("path.write_text(text)", "pass"))
            self.assertNotEqual(verify(), 0)
            delayed = edited.replace("path.write_text(text)",
                "if name != 'src/app.txt': Path(__file__).with_name('src').joinpath('app.txt').write_text('revised\\n')")
            script.write_text(delayed)
            self.assertNotEqual(verify(), 0)
            source.write_text("original\n")
            Path(tmp, "src/other.txt").write_text("different\n")
            change = 'world.put("src/app.txt", "revised\\n")'
            twice = edited.replace(change, change + "; " + change.replace("app.txt", "other.txt"))
            script.write_text(twice.replace("path.write_text(text)",
                                            "if name != 'src/app.txt': path.write_text(text)"))
            self.assertNotEqual(verify(), 0)
            script.write_text(edited)
            self.assertEqual(verify(), 0)
            self.assertNotEqual(verify(), 0)  # unchanged since the previous operation
            # Moving setup into a new function keeps its original order and receiver.
            setup, check = scenario.split("    before_review(", 1)
            extracted = (setup.replace("def red_gate(", "def prepare(")
                         + "def red_gate(world):\n    prepare(world)\n    before_review(" + check)
            for edit in (extracted.replace("prepare(world)\n", "if False: prepare(world)\n"),
                         extracted.replace("prepare(world)\n", "prepare(SimpleNamespace(put=put))\n"),
                         extracted.replace("def red_gate", "prepare = lambda world: None\ndef red_gate"),
                         extracted.replace("def prepare(world):", "def prepare(world):\n    return")):
                script.write_text(valid.replace(scenario, edit))
                self.assertNotEqual(verify(), 0)
            script.write_text(valid.replace(scenario, extracted))
            self.assertEqual(verify(), 0)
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

    def test_local_import_changes_an_unchanged_checker(self):
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as work:
            base, candidate = Path(work, "base"), Path(work, "candidate")
            source = SOURCE.replace("def no_review(world):",
                "def no_review(world):\n    from policy_local import allowed\n    assert allowed")
            for root in (base, candidate):
                copy_gate_inputs(root)
                (root / "tools/whole-way.py").write_text(source)
                (root / "tools/policy_local.py").write_text(f"allowed = {root == base}\n")
            repeats = []
            def controls(progress, phase, command, names, *args):
                if phase == "candidate checker":
                    repeats.extend(names)
                return set()
            with patch.dict(gate.__globals__, HERE=str(base / "tools"), try_all=lambda *_: [],
                            prove=lambda *_: [], failed_controls=controls):
                gate(str(candidate))
            self.assertCountEqual(repeats, ["files", *ways["WAYS"]])

    def test_runner_and_installed_project_are_separate_fault_inputs(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as work:
            base, candidate = Path(work, "base"), Path(work, "candidate")
            copytree(CHECK.parents[1], base, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            copytree(base, candidate, symlinks=True)
            checker = candidate / "tools/whole-way.py"
            checker.write_text(SOURCE.replace("def try_way(standards, folder, name):",
                "def try_way(standards, folder, name):\n    print(name)"))
            faults = runpy.run_path(str(CHECK.with_name("faults.py")))["FAULTS"]
            projects = {k for k, f in faults.items() if f[0] not in ways["SOURCE_PROBES"]}
            self.assertTrue(projects)
            def compare(reject=False):
                batches, controls = {}, []
                def count(root, batch, *_):
                    batches[Path(root)] = set(batch)
                    return []
                def candidate_control(command, *args, **kwargs):
                    controls.append(command)
                    return int(reject and str(base) in command)
                history = Path(work, "this-comparison")
                def scoped(progress, phase, command, names, confirmed, directory, allow_subset=True):
                    self.assertEqual(directory, history)
                    return ways["failed_controls"](progress, phase, command, names, confirmed, directory,
                                                   allow_subset)
                with patch.dict(gate.__globals__, failed_controls=scoped, HERE=str(base / "tools"), try_all=lambda *_: [],
                                prove=count, run_candidate=candidate_control):
                    self.assertEqual(bool(gate(str(candidate), history=history)), reject)
                if len(controls) == 2:
                    self.assertIn(str(base), controls[1])
                    self.assertIn("--only", controls[1])
                elif reject:
                    self.fail("the old checkout was not checked")
                self.assertNotIn("--only", controls[0])
                self.assertEqual(batches[candidate], set(faults))
                return batches.get(base, set()) & projects
            # The runner can inspect which root it is probing. Without a
            # proven local change the original mutations must still run.
            self.assertEqual(compare(), projects)
            # A failing pristine baseline rejects the change before injection.
            self.assertFalse(compare(reject=True))
            with (candidate / "templates/review/lib/common.sh").open("a") as out:
                out.write("\n# project helper changed\n")
            self.assertEqual(compare(), projects)

    def test_changed_scenario_keeps_the_affected_baseline_and_all_candidate_probes(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        faults = runpy.run_path(str(CHECK.with_name("faults.py")))["FAULTS"]
        projects = {k for k, fault in faults.items() if fault[0] not in ways["SOURCE_PROBES"]}
        with tempfile.TemporaryDirectory() as tmp:
            base, candidate = Path(tmp, "base"), Path(tmp, "candidate")
            copytree(CHECK.parents[1], base, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            copytree(base, candidate, symlinks=True)
            checker = candidate / "tools/whole-way.py"
            batches = {}

            def record(root, batch, *_):
                batches[Path(root)] = set(batch)
                return []

            def compare(expected):
                batches.clear()
                with patch.dict(gate.__globals__, HERE=str(base / "tools"), try_all=lambda *_: [],
                                prove=record, run_candidate=lambda *a, **k: 0):
                    self.assertFalse(gate(str(candidate)))
                self.assertEqual(batches[candidate], set(faults))
                self.assertEqual(batches.get(base, set()) & projects, expected)

            addition = ('def extra(world):\n    world.put("src/app.txt", "two\\n")\n'
                        '    goes("the landing", world.land())\n\nWAYS = {\n    "separate": extra,')
            checker.write_text(SOURCE.replace("def failed_qa(world):", "def failed_qa(world):\n    print(1)"))
            compare(set())
            unit = candidate / "tools/test_check_reach.py"
            unit.write_text(unit.read_text() + "\n# independent test edit\n")
            compare(set())
            (candidate / "README.md").write_text("different notes")
            compare(set())
            checker.write_text(SOURCE.replace("WAYS = {", addition))
            compare(set())
            for path in ("tools/test_check_reach.py", "standards/testing.md"):
                with (candidate / path).open("a") as out:
                    out.write("\n# Accompany the changed scenario.\n")
                compare(set())
                for key in faults:
                    if faults[key][0] in ways["SOURCE_PROBES"]:
                        self.assertIn(key, batches[base])
            checker.write_text(SOURCE.replace("def to_merge(world):", "def to_merge(world):\n    print(1)"))
            changed = {"stops: another task's file", "stops: a red check", "stops: a red test",
                       "stops: not what was asked"}
            affected = {k for k in projects if faults[k][0] in changed}
            self.assertTrue(affected and affected < projects)
            compare(set())
            self.assertTrue(affected <= batches[candidate])
            def disappeared(*args, **kwargs):
                if kwargs.get("ignore_content"):
                    raise FileNotFoundError("project changed during the scan")
                return original(*args, **kwargs)
            original = ways["snapshot_key"]
            batches.clear()
            with patch.dict(gate.__globals__, HERE=str(base / "tools"), try_all=lambda *_: [],
                            prove=record, run_candidate=lambda *a, **k: 0, snapshot_key=disappeared):
                reasons = gate(str(candidate))
            self.assertTrue(any("project changed during the scan" in reason for reason in reasons))
            self.assertEqual(batches[base], set(faults))
            self.assertEqual(batches[candidate], set(faults))
            library = candidate / "templates/review/lib/common.sh"
            library.write_bytes(library.read_bytes() + b"\n# dependency changed\n")
            compare(projects)

    def test_project_faults_follow_definitions_instead_of_inventory_comments(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            base, candidate = Path(tmp, "base"), Path(tmp, "candidate")
            copytree(CHECK.parents[1], base, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            copytree(base, candidate, symlinks=True)
            helper = candidate / "tools/faults.py"
            faults = runpy.run_path(str(helper))["FAULTS"]
            projects = {k for k, f in faults.items() if f[0] not in ways["SOURCE_PROBES"]}
            key = min(projects)
            original = helper.read_text()
            for edit, expected in (("# inventory comment", set()),
                                   (f"FAULTS[{key!r}] = {(*faults[key][:3], faults[key][3]+' ')!r}", {key})):
                batches = {}
                def collect(root, batch, *_):
                    batches[Path(root)] = dict(batch)
                    return []
                helper.write_text(original + "\n" + edit + "\n")
                with self.subTest(edit=edit), patch.dict(gate.__globals__, HERE=str(base / "tools"),
                        try_all=lambda *_: [], prove=collect):
                    self.assertFalse(gate(str(candidate)))
                    self.assertEqual(batches[candidate], runpy.run_path(str(helper))["FAULTS"])
                    self.assertEqual(set(batches.get(base, {})) & projects, expected)

    def test_new_commands_keep_one_project_fault_run_only_when_independent(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            base, candidate = Path(tmp, "base"), Path(tmp, "candidate")
            copytree(CHECK.parents[1], base, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            copytree(base, candidate, symlinks=True)
            helper = candidate / "tools/faults.py"
            faults = runpy.run_path(str(helper))["FAULTS"]
            projects = {k for k, f in faults.items() if f[0] not in ways["SOURCE_PROBES"]}
            # The base includes this test. Use fresh module names so its
            # source does not already reference the candidate commands.
            left, right = ("export_" + side for side in ("first", "second"))
            for name in (left, right):
                (candidate / "tools" / (name + ".py")).write_text("value = 1\n")
                (candidate / "tools" / ("test_" + name + ".py")).write_text(
                    f"import unittest, {name}\nclass Check(unittest.TestCase):\n"
                    f"    def test_value(self): self.assertEqual({name}.value, 1)\n")
            for edit, expected in (("value = 1", set()), (f"import {right}", projects)):
                batches = {}
                def collect(root, batch, *_):
                    batches[Path(root)] = dict(batch)
                    return []
                (candidate / "tools" / (left + ".py")).write_text(edit)
                with self.subTest(edit=edit), patch.dict(gate.__globals__, HERE=str(base / "tools"),
                        try_all=lambda *_: [], prove=collect):
                    self.assertFalse(gate(str(candidate)))
                    self.assertEqual(batches[candidate], runpy.run_path(str(helper))["FAULTS"])
                    self.assertEqual(set(batches.get(base, {})) & projects, expected)

    def test_comment_and_readme_do_not_duplicate_project_probes(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            base, candidate = Path(tmp, "base"), Path(tmp, "candidate")
            copytree(CHECK.parents[1], base, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            copytree(base, candidate, symlinks=True)
            calls = {}
            def count(root, batch, *_):
                calls[Path(root)] = set(batch)
                return []
            def compare():
                calls.clear()
                with patch.dict(gate.__globals__, HERE=str(base / "tools"),
                                try_all=lambda *_: [], prove=count,
                                run_candidate=lambda *a, **k: (0 if (candidate / "templates/helper").is_symlink()
                                                             else self.fail("unexpected new scenario"))):
                    self.assertFalse(gate(str(candidate)))
                self.assertEqual(calls[candidate], set(faults))
                return calls.get(base, set()) & projects

            faults = runpy.run_path(str(CHECK.with_name("faults.py")))["FAULTS"]
            projects = {k for k, f in faults.items() if f[0] not in ways["SOURCE_PROBES"]}
            self.assertTrue(projects)
            hook = candidate / ".githooks/post-checkout"
            original = hook.read_bytes()
            hook.write_bytes(original + b"exit 1\n")
            self.assertEqual(compare(), projects)
            hook.write_bytes(original)
            attributes = candidate / ".gitattributes"
            attributes.write_text("update.sh text eol=crlf\n")
            self.assertEqual(compare(), projects)
            attributes.unlink()
            for root in (base, candidate):
                (root / "helper").write_text(root.name)
                (root / "templates/helper").symlink_to("../helper")
            self.assertEqual(compare(), projects)
            for root in (base, candidate):
                (root / "templates/helper").unlink()
                (root / "helper").unlink()
            skill = candidate / ".agents/skills/temporary/SKILL.md"
            skill.parent.mkdir()
            skill.write_text("New installed skill")
            self.assertEqual(compare(), projects)
            skill.unlink()
            skill.parent.rmdir()
            template = next((candidate / "templates/agents").glob("*.md"))
            module = candidate / "tools/test_stack_chain.py"
            original = template.read_bytes(), module.read_bytes()
            template.write_bytes(original[0] + b"\nChanged template.\n")
            module.write_bytes(original[1] + b"\n# New assertion\n")
            updates = {k for k in projects if faults[k][0] == "an update of the standards"}
            self.assertTrue(updates and projects - updates)
            self.assertEqual(compare(), updates)
            module.write_bytes(original[1])
            self.assertEqual(compare(), updates)
            template.write_bytes(original[0])
            installed = candidate / ".agents/skills/next/SKILL.md"
            body = installed.read_bytes()
            installed.write_bytes(body + b"\nMore explanation.\n")
            self.assertEqual(compare(), updates)
            config = candidate / "templates/agents/agents.conf"
            settings = config.read_bytes()
            config.write_bytes(settings + b"\n# new setting\n")
            self.assertEqual(compare(), projects)
            config.write_bytes(settings)
            installed.write_bytes(body)
            checker = candidate / "tools/whole-way.py"
            driver = candidate / "tools/integration_gate.py"
            driver.write_bytes(driver.read_bytes() + b"\n# driver documentation\n")
            self.assertFalse(compare())
            (candidate / "README.md").write_text("new documentation")
            self.assertFalse(compare())
            checker.write_text(SOURCE + "\n# wording only\n")
            self.assertFalse(compare())
            self.assertNotEqual(ways["snapshot_key"]([base / "tools"]),
                                ways["snapshot_key"]([candidate / "tools"]))
            unit = candidate / "tools/test_stack_chain.py"
            unit.write_bytes(unit.read_bytes() + b"\n# unit wording only\n")
            self.assertFalse(compare())
            updater = candidate / "update.sh"
            updater.write_bytes(updater.read_bytes() + b"\nexit 1\n")
            self.assertEqual(compare(), projects)
            updater.write_bytes((base / "update.sh").read_bytes())
            common = candidate / "templates/review/lib/common.sh"
            common.write_bytes(common.read_bytes() + b"\n# shared input changed\n")
            self.assertEqual(compare(), projects)
            common.write_bytes((base / "templates/review/lib/common.sh").read_bytes())
            target = candidate / "templates/review/lib/land.sh"
            target.write_bytes(target.read_bytes() + b"\n# target changed\n")
            self.assertEqual(compare(), projects)
            helper = candidate / "tools/faults.py"
            helper.write_bytes(helper.read_bytes() + b"\n# changed helper\n")
            self.assertEqual(compare(), projects)

    def test_comment_only_change_does_not_repeat_scenarios(self):
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            copy_gate_inputs(root)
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
        # Exercise the observer, including its real slot acquisition, in
        # a disposable queue. Other suites must not consume this timeout.
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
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
class Broken(Exception): {ways["Broken"].__doc__!r}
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

    def test_revised_failure_distinguishes_settings_from_file_paths(self):
        import ast
        import inspect
        from observe_checks import revised_failure
        source = inspect.getsource(ways["setting_by_hand"])
        original = ast.parse(source).body[0]
        replacement = source.replace("def setting_by_hand(", "def replacement(")
        self.assertIsNotNone(revised_failure(original, ast.parse(replacement).body[0], []))
        changed = replacement.replace('ASK_AFTER_RUNS="99"', 'ASK_AFTER_RUNS="98"')
        self.assertIsNone(revised_failure(original, ast.parse(changed).body[0], []))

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
            revised = source.replace("{step} stops work that may land", "Error in {step}")
            self.assertNotEqual(revised, source)
            for code, verdict in ((source, 0), (revised, 0),
                                  (source.replace("if code:", "if True:"), 1),
                                  (source.replace('goes("the landing", world.land())',
                                                  'world.land(); raise Broken("unrelated")'), 1)):
                with self.subTest(verdict=verdict):
                    script.write_text(code)
                    self.assertEqual(ways["run_candidate"](fixture_command(script), ["stops: no review"],
                                                           slot.fileno(), "land.sh"), verdict)

            # A new mutation goes to the replacement. The original mutation must
            # still reach the preserved callback even if the replacement is broken.
            alternate = inspect.getsource(ways["no_review"]).replace(
                "def no_review(", "def replacement(").replace("src/app.txt", "src/other.txt")
            Path(tmp, "src").mkdir()
            fixture = source.replace("def put(self, *args): pass", """project = lib
    def put(self, path, data): (self.project / path).write_text(data)""")
            pair = fixture.replace('WAYS = {"stops: no review": no_review}', alternate + """
REVISED_WAYS = {"stops: no review": "prior review"}
WAYS = {"stops: no review": replacement, "prior review": no_review}
""")
            broken = pair.replace('goes("the landing", world.land())',
                                  'world.land(); raise Broken("unrelated")', 1)
            unrelated = alternate.replace('goes("the landing", world.land())',
                                          'world.land(); raise Broken("other")')
            for program, old, verdict in ((pair, False, 0), (broken, True, 1),
                                          (broken, False, 0),
                                          (pair.replace(alternate, unrelated), False, 1),
                                          (pair.replace("(self.project / path).write_text(data)", "pass"), False, 1)):
                Path(tmp, "src/other.txt").unlink(missing_ok=True)
                with self.subTest(old=old, verdict=verdict):
                    script.write_text(program)
                    self.assertEqual(ways["run_candidate"](fixture_command(script), ["stops: no review"],
                                                           slot.fileno(), "land.sh", original_fault=old), verdict)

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
                if phase == "candidate checker":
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

    def test_shell_inventory_refuses_partial_listing(self):
        with patch("os.listdir", side_effect=PermissionError("unreadable")):
            with self.assertRaises(PermissionError):
                ways["shell_inputs"](CHECK.parents[1], ways["STOP_WAY"])

    def test_new_part_reuses_only_unchanged_shared_setup(self):
        import integration_gate as gate
        import shutil
        with tempfile.TemporaryDirectory() as d:
            base, tip = Path(d) / "base", Path(d) / "tip"
            shutil.copytree(CHECK.parents[1], base, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            script = Path("templates/review/lib/selftest.sh")
            source = (base / script).read_text()
            split = "# part: remote\n"
            shutil.copytree(base, tip, symlinks=True)

            def verify(body, original=source):
                (tip / script).write_text(original.replace(split, "# part: extra\n" + body + split))
                return gate.verified_revision(base, tip, ways["load"], ways["check_workers"],
                                              requested=lambda key: key == "publish-extra")

            assertion = 'holds "new worker has a folder" test -d "$WORK"\n'
            self.assertTrue(verify(assertion))
            self.assertFalse(verify(assertion.replace("test -d", "test -f")))
            self.assertFalse(verify("exit 0\n" + assertion))
            self.assertFalse(verify(assertion, source.replace("# suite: publish\n",
                                                               "# suite: publish\nfalse\n")))

    def test_replay_tracks_sourced_assertions_when_both_files_move(self):
        import integration_gate as gate
        import shutil
        with tempfile.TemporaryDirectory() as d:
            base, tip = Path(d) / "base", Path(d) / "candidate"
            shutil.copytree(CHECK.parents[1], base, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            lib = Path("templates/review/lib")
            script = base / lib / "selftest.sh"
            source = script.read_text()
            prefix = source.split("# suite: tools\n")[0] + "# suite: tools\n"
            finish = "# suite: finish\n" + source.split("# suite: finish\n")[1]
            body = '. "$LIB_DIR/probe.sh"\nprobe\nholds "folder" test -d "$WORK"\n'
            script.write_text(prefix + body + finish)
            probe = 'probe() { holds "library" test -d "$LIB_DIR"; }\n'
            (base / lib / "probe.sh").write_text("\n" * 1500 + probe)
            shutil.copytree(base, tip, symlinks=True)
            (tip / lib / "selftest.sh").write_text(
                prefix + 'mkdir "$WORK/new"\n' + body + 'holds "new" test -d "$WORK/new"\n' + finish)

            def verify(contents):
                (tip / lib / "probe.sh").write_text("# shifted\n" + contents)
                return gate.verified_revision(base, tip, ways["load"], ways["check_workers"],
                                              requested=lambda key: key == "tools", require_replay=True)

            self.assertTrue(verify(probe))
            self.assertFalse(verify(probe.replace("$LIB_DIR", "$WORK")))
            self.assertFalse(verify("probe() { :; }\n"))

    def test_worker_requests_match_replay_executions(self):
        import contextlib
        import integration_gate as gate
        import shutil
        import subprocess
        with tempfile.TemporaryDirectory() as folder:
            a, b = (Path(folder) / name for name in ('original', 'candidate'))
            shutil.copytree(CHECK.parents[1], a, symlinks=True,
                            ignore=shutil.ignore_patterns('.git', '__pycache__'))
            shutil.copytree(a, b, symlinks=True)
            script = Path('templates/review/lib/selftest.sh')
            source = (a / script).read_text()
            prefix = source.partition('# suite: tools\n')[0] + '# suite: tools\n'
            finish = '# suite: finish\n' + source.partition('# suite: finish\n')[2]
            before = 'echo yes >"$WORK/value"\nholds "initial" test -s "$WORK/value"\n'
            after = 'holds "result" grep -q yes "$WORK/value"\n'
            def suite(body, paired):
                if paired:
                    body = '# part: first\n' + body + '# part: second\n' + body
                return prefix + body + finish
            run = subprocess.run

            def trial(value='yes', grant=True, paired=False):
                events = []
                extra = f'peer={value}\nholds "extra" test "$peer" = yes\n'
                (a / script).write_text(suite(before + after, paired))
                (b / script).write_text(suite(before + extra + after, paired))

                @contextlib.contextmanager
                def worker():
                    events.append('request')
                    try:
                        yield grant
                    finally:
                        events.append('release')

                def observe(args, **kwargs):
                    if args[0] == 'bash' and Path(args[1]).name == 'run-group':
                        events.append('run')
                    return run(args, **kwargs)

                with patch.object(subprocess, 'run', observe):
                    result = gate.verified_revision(a, b, ways['load'], lambda: {'worker': worker},
                                                    requested=lambda k: k.split('-')[0] == 'tools',
                                                    require_replay=True)
                return result, events

            execution = ['request', 'run', 'release']
            self.assertEqual(trial(), (True, execution * 2))
            self.assertEqual(trial(paired=True), (True, execution * 4))
            self.assertEqual(trial('wrong'), (False, execution * 2))
            self.assertEqual(trial(grant=False), (False, ['request', 'release']))
            with (b / 'templates/review/lib/common.sh').open('a') as out:
                out.write('\n# changed input\n')
            self.assertEqual(trial(), (True, execution * 3))

    def test_replay_keeps_the_original_check_on_the_candidate(self):
        import shutil
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as d:
            a, b = (Path(d) / 'a', Path(d) / 'b')
            shutil.copytree(CHECK.parents[1], a, symlinks=True, ignore=shutil.ignore_patterns('.git', '__pycache__'))
            shutil.copytree(a, b, symlinks=True)
            script = Path('templates/review/lib/selftest.sh')
            source = (a / script).read_text()
            prefix = source.split('# suite: tools\n')[0] + '# suite: tools\n'
            finish = '# suite: finish\n' + source.split('# suite: finish\n')[1]

            def make(root, body):
                (root / script).write_text(prefix + body + finish)
            old = 'printf \'ready\\n\' >"$WORK/value"\nsays "value exists" "ready" "$WORK/value"\n'
            new = 'cat >"$WORK/value" <<\'END\'\nready now\nEND\nsays "value exists" "ready" "$WORK/value"\nholds "extra line" test -s "$WORK/value"\n'
            make(a, old)
            make(b, new)

            def valid():
                return gate.verified_revision(a, b, ways['load'], ways['check_workers'],
                    requested=lambda key: key == 'tools', require_replay=True)
            self.assertFalse(gate.verified_revision(a, b, ways['load'], ways['check_workers']))
            self.assertTrue(valid())
            for broken in [new.replace('ready now', 'failed'), new.replace('says "value exists"', 'true "value exists"'), new.replace('says "value exists"', 'false && says "value exists"'), new.replace('"ready"', '"rea"')]:
                make(b, broken)
                self.assertFalse(valid(), broken)
            make(b, new)
            make(a, old.replace('ready\\n', 'wrong\\n'))
            self.assertFalse(valid())

    def test_silent_conditions_survive_replay(self):
        import integration_gate as gate
        visible = 'says "still active" "ok" "$WORK/log"\n'
        for line in ('[ -s "$WORK/log" ] || exit 1\n', 'test -f existing\n',
                     'python3 - <<\'END\' || exit 1\nassert good\nEND\n'):
            with self.subTest(line=line):
                self.assertFalse(gate.retained_program(visible + line, visible))
                self.assertFalse(gate.retained_program(visible + line, visible + '# ' + line))
                self.assertFalse(gate.retained_program(visible + line * 2, visible + line))
                self.assertTrue(gate.retained_program(line, line + visible))

    def test_embedded_data_cannot_hide_a_program_change(self):
        import integration_gate as gate
        script = "python3 - <<'END'\nassert ok\nEND\n"
        self.assertFalse(gate.retained_program(script, script.replace('assert ok', 'pass')))
        self.assertFalse(gate.retained_program(script, script.replace('assert', 'if False: assert')))
        self.assertFalse(gate.retained_program(script, script.replace('ok', 'True')))
        self.assertFalse(gate.retained_program(script, script.replace('python3', 'cat')))

    def test_data_changes_must_not_suppress_silent_operands(self):
        import integration_gate as gate
        inputs = ['printf \'before\\n\' >"$WORK/log"\n',
                  'cat >"$WORK/log" <<\'END\'\nbefore\nEND\n']
        guards = ['[[ $(<"$WORK/log") = after || -f "$WORK/required" ]] || exit 1\n',
                  'python3 - <<\'END\'\nif ready():\n    assert good()\nEND\n',
                  'validate_file "$WORK/log"\n', 'if [ -s "$WORK/log" ]; then run; fi\n']
        visible = 'holds "visible" test -s "$WORK/log"\n'
        for setup in inputs:
            for guard in guards:
                old = setup + guard + visible
                self.assertFalse(gate.retained_program(old, old.replace("before", "after")))
                self.assertTrue(gate.retained_program(guard, guard + visible))
            self.assertTrue(gate.retained_program(setup + visible, setup.replace("before", "after") + visible))

    def test_verified_additions_across_worker_boundaries(self):
        import integration_gate as gate
        import shutil
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "base", Path(d) / "candidate"
            shutil.copytree(CHECK.parents[1], a, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            shutil.copytree(a, b, symlinks=True)
            script = Path("templates/review/lib/selftest.sh")
            source = (a / script).read_text()
            prefix = source.split("# suite: review\n")[0]
            finish = "# suite: finish\n" + source.split("# suite: finish\n")[1]
            header = "".join(f'# suite: {name}\nholds "{name}" test -d "$WORK"\n'
                             for name in ("review", "publish", "setup", "update"))
            header += "# suite: tools\n# part: core\n"
            first = 'holds "folder" test -d "$WORK"\n'
            last = 'holds "repository" test -d "$LIB_DIR"\n'
            extra = 'echo done >"$WORK/new"\nholds "new" test -s "$WORK/new"\n'
            (a / script).write_text(prefix + header + first + last + finish)

            def valid(body, setup=""):
                (b / script).write_text(prefix + setup + header + body + finish)
                return gate.verified_revision(a, b, ways["load"], ways["check_workers"],
                                              requested=lambda key: bool(setup) or key.startswith("tools-"),
                                              require_replay=True)

            for body, setup in ((first + extra + last, ""),
                                (first + last + "# part: independent\n" + extra, ""),
                                (first + last, 'echo setup >"$WORK/prepared"\n')):
                with self.subTest(body=body, setup=setup):
                    self.assertTrue(valid(body, setup))
            self.assertFalse(valid(first + extra))
            self.assertFalse(valid(first + last + "# part: independent\n" + extra + 'false && missing\n'))
            self.assertFalse(valid(first + last, 'exit 0\n'))

    def test_inserted_setup_cannot_hide_a_later_operand(self):
        import integration_gate as gate
        import shutil
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "base", Path(d) / "candidate"
            shutil.copytree(CHECK.parents[1], a, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            shutil.copytree(a, b, symlinks=True)
            script = Path("templates/review/lib/selftest.sh")
            source = (a / script).read_text()
            prefix = source.split("# suite: tools\n")[0] + "# suite: tools\n"
            finish = "# suite: finish\n" + source.split("# suite: finish\n")[1]
            first = 'holds "folder" test -d "$WORK"\n'
            extra = 'mkdir "$WORK/added"\nholds "added" test -d "$WORK/added"\n'
            for guard in ('[[ -d "$WORK/added" || -d "$WORK" ]] || exit 1\n',
                          'python3 -c \'import os; assert os.path.isdir("added") or os.path.isdir(".")\'\n'):
                with self.subTest(guard=guard):
                    (a / script).write_text(prefix + first + guard + finish)
                    (b / script).write_text(prefix + first + extra + guard + finish)
                    self.assertFalse(gate.verified_revision(a, b, ways["load"], ways["check_workers"],
                                     requested=lambda key: key == "tools", require_replay=True))

    def test_revised_command_still_checks_the_actual_exit_and_output(self):
        import integration_gate as gate
        import shutil
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "base", Path(d) / "candidate"
            shutil.copytree(CHECK.parents[1], a, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            shutil.copytree(a, b, symlinks=True)
            script = Path("templates/review/lib/selftest.sh")
            source = (a / script).read_text()
            prefix = source.split("# suite: tools\n")[0] + "# suite: tools\n"
            finish = "# suite: finish\n" + source.split("# suite: finish\n")[1]
            for root in (a, b):
                (root / script.parent / "render.sh").write_text(
                    'case "$1" in old|new) echo ready ;; bad) echo error ;; *) echo ready; exit 4 ;; esac\n')
            body = ('holds "work" test -d "$WORK"\n'
                    'bash "$LIB_DIR/render.sh" old >"$WORK/log"\n'
                    'check "output" 0 "ready" "$?" "$WORK/log"\n'
                    'holds "result" test -s "$WORK/log"\n')
            (a / script).write_text(prefix + body + finish)
            def valid(candidate):
                (b / script).write_text(prefix + candidate + finish)
                return gate.verified_revision(a, b, ways["load"], ways["check_workers"],
                                              requested=lambda key: key == "tools", require_replay=True)
            self.assertTrue(valid(body.replace(" old ", " new ")))
            for value in ("bad", "failed", "new && true", "new; true"):
                self.assertFalse(valid(body.replace(" old ", " " + value + " ")), value)
            self.assertFalse(valid(body.replace(" old ", " new ").replace('"$?"', '"0"')))
            (b / script.parent / "render.sh").write_text('test "$1" = new && echo ready\n')
            self.assertFalse(valid(body.replace(" old ", " new ")))

    def test_embedded_revision_preserves_silent_checks_in_setup(self):
        import integration_gate as gate
        def block(code):
            return "python3 - <<'END' || exit 1\nvalue = 2\n" + code + "assert value == 2\nEND\n"
        for check in ("if value != 2: raise AssertionError()\n",
                      "if value != 2: sys.exit(1)\n", "verify(value)\n",
                      "check = compare(value)\n", "assertions.validate(value)\n"):
            with self.subTest(check=check):
                self.assertIsNone(gate.embedded_revision(block(check), block("")))
                self.assertIsNone(gate.embedded_revision(block(check), block("if False: " + check)))
        self.assertIsNone(gate.embedded_revision(block("verify(value)\n"),
                                                  block("verify = lambda _: None\nverify(value)\n")))

    def test_setup_cannot_disable_a_non_assert_check(self):
        import integration_gate as gate
        def block(expr, extra=""):
            return ("python3 - <<'END' || exit 1\nassert ready\n" + extra +
                    "value = " + expr + "\nif value == 2: verify(value)\nEND\n")
        for value in ("int('3')", "__import__('sys').exit(0)", "(verify := lambda _: None)",
                      "3", "sum([0, 3])"):
            with self.subTest(value=value):
                self.assertIsNone(gate.embedded_revision(block("2"), block(value)))
        for setup in ("assert (verify := lambda _: None)\n", "assert sys.exit(0)\n",
                      "def helper(x=sys.exit(0)): pass\n"):
            with self.subTest(setup=setup):
                self.assertIsNone(gate.embedded_revision(block("2"), block("2", setup)))

    def test_replay_preserves_progress_and_requires_embedded_checks(self):
        import shutil
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as d:
            base, tip = Path(d) / "base", Path(d) / "candidate"
            shutil.copytree(CHECK.parents[1], base, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            shutil.copytree(base, tip, symlinks=True)
            script = Path("templates/review/lib/selftest.sh")
            source = (base / script).read_text()
            prefix = source.split("# suite: tools\n")[0] + "# suite: tools\n"
            finish = "# suite: finish\n" + source.split("# suite: finish\n")[1]
            visible = 'holds "folder" test -d "$WORK"\n'
            before = "printf 'ready\\n' >\"$WORK/value\"\n"
            nested = ("python3 - \"$WORK/value\" <<'END' || exit 1\nimport sys\nfrom pathlib import Path\n"
                      "if Path(sys.argv[1]).read_text().strip() == 'ready':\n"
                      "    assert Path(sys.argv[1]).is_file()\nEND\n")
            def write(root, text):
                (root / script).write_text(prefix + text + visible + finish)
            write(base, before + nested)
            write(tip, before.replace("ready", "skipped") + nested)
            with self.subTest("conditional"):
                self.assertFalse(gate.verified_revision(base, tip, ways["load"], ways["check_workers"],
                                                        requested=lambda k: k == "tools", require_replay=True))
            with self.subTest("still executed"):
                write(tip, before.replace("ready", "  ready  ") + nested)
                self.assertTrue(gate.verified_revision(base, tip, ways["load"], ways["check_workers"],
                                                       requested=lambda k: k == "tools", require_replay=True))
            write(base, "")
            write(tip, 'holds "library" test -d "$LIB_DIR"\n')
            drive = runpy.run_path(str(base / "tools/whole-way.py"))["gate"]
            progress, cache = Path(d) / "progress", Path(d) / "cache"
            progress.mkdir()
            cache.mkdir()
            runs, controls, probes = [], [], []
            def scenarios(tree, only, mode, checkpoint, saved):
                runs.append((checkpoint, saved))
                return []
            def controls_seen(_, phase, *args):
                controls.append(phase)
                return set()
            def faults(tree, batch, *args):
                probes.append(Path(tree))
                return []
            with patch.dict(drive.__globals__, try_all=scenarios, failed_controls=controls_seen,
                            prove=faults, lost_cases=lambda *_: ["multiline shell source"]):
                self.assertEqual(drive(str(tip), "revise tools — add library observation", progress, cache), [])
                self.assertCountEqual(probes, [base, tip])
                staged = progress / "base-faults"
                staged.replace(cache / staged.read_text())
                probes.clear()
                self.assertEqual(drive(str(tip), "revise tools — add library observation", progress, cache), [])
            self.assertEqual(len(runs), 2)
            inputs = ways["snapshot_key"]([base, tip])
            for checkpoint, history in runs:
                self.assertEqual(history, cache / "retries" / inputs)
                self.assertEqual(checkpoint, progress / inputs)
            self.assertNotIn("candidate checker", controls)
            self.assertEqual(probes, [tip])

    def test_unclassified_changes_run_full_groups_without_credit_for_missing_checks(self):
        import integration_gate as gate
        import shutil
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as d:
            base, tip = Path(d) / "base", Path(d) / "candidate"
            shutil.copytree(CHECK.parents[1], base, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            shutil.copytree(base, tip, symlinks=True)
            script = Path("templates/review/lib/selftest.sh")
            source = (base / script).read_text()
            prefix = source.split("# suite: tools\n")[0] + "# suite: tools\n"
            finish = "# suite: finish\n" + source.split("# suite: finish\n")[1]
            library = script.with_name("common.sh")
            first = 'holds "folder" test -d "$WORK"\n'
            last = 'holds "library" test -d "$LIB_DIR"\n'
            left = 'mkdir "$WORK/one"\nholds "first" test -d "$WORK/one"\n'
            right = 'touch "$WORK/two"\nholds "second" test -f "$WORK/two"\n'
            def compare(old, new):
                for root, text in ((base, old), (tip, new)):
                    (root / script).write_text(prefix + text + finish)
                paired = set()
                with patch.object(gate, "record_assertions", wraps=gate.record_assertions) as ran:
                    result = gate.verified_revision(base, tip, ways["load"], ways["check_workers"],
                                                    requested=lambda key: key == "tools",
                                                    require_replay=True, paired=paired)
                return result, paired, ran.call_count
            new = left + first + right + last
            # With identical worker inputs the old program need only run once.
            self.assertEqual(compare(first + last, new), (True, {"tools"}, 2))
            # A different library must bring back the original-on-candidate run.
            with (tip / library).open("a") as stream:
                stream.write("\n# updated library\n")
            self.assertEqual(compare(first + last, new), (True, {"tools"}, 3))
            continued = 'holds "continued" \\\n  test -d "$WORK"\n'
            self.assertEqual(compare(first + last, first + continued + last),
                             (True, {"tools"}, 3))
            self.assertFalse(compare(first + last, first + last + continued + "false\n")[0])
            self.assertFalse(compare(first + last, first + "false && " + continued + last)[0])
            # A fixture can change while unrelated observations are added far apart.
            write = "printf 'ready\\n' >\"$WORK/value\"\n"
            more = write.replace("ready", "ready now")
            final = 'says "value" "ready" "$WORK/value"\n'
            before = write + first + final + last
            after = more + left + first + right + final + last
            self.assertEqual(compare(before, after), (True, {"tools"}, 3))
            self.assertFalse(compare(before, after.replace(final, ""))[0])
            self.assertFalse(compare(before, after.replace("ready now", "no"))[0])
            self.assertFalse(compare(before, after.replace(final, "false && " + final))[0])
            for broken in (new.replace(first, ""), new.replace(first, "false && " + first),
                           new.replace("test -d", "test -f"), new.replace("touch ", "false && touch "),
                           new.replace('holds "second"', 'false && holds "second"')):
                with self.subTest(broken=broken):
                    self.assertFalse(compare(first + last, broken)[0])
            self.assertFalse(compare(first + "exit 1\n" + last, new)[0])

    def test_full_revision_runs_both_programs_and_refuses_silent_loss(self):
        import integration_gate as gate
        import shutil
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "base", Path(d) / "candidate"
            shutil.copytree(CHECK.parents[1], a, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            shutil.copytree(a, b, symlinks=True)
            script = Path("templates/review/lib/selftest.sh")
            source = (a / script).read_text()
            prefix = source.split("# suite: tools\n")[0] + "# suite: tools\n"
            finish = "# suite: finish\n" + source.split("# suite: finish\n")[1]
            old = ("python3 - <<'END' || exit 1\nvalue = 2\nassert value == 2\nEND\n"
                   'holds "folder" test -d "$WORK"\n')
            new = old.replace("value = 2", "values = [1, 1]\nvalue = sum(values)")
            paired = set()
            def verify(left, right):
                (a / script).write_text(prefix + left + finish)
                (b / script).write_text(prefix + right + finish)
                return gate.verified_revision(a, b, ways["load"], ways["check_workers"],
                                              requested=lambda key: key == "tools", require_replay=True,
                                              paired=paired)
            self.assertTrue(verify(old, new))
            self.assertEqual(paired, {"tools"})
            for broken in (new.replace("assert value == 2", "pass"),
                           new.replace("assert value", "if False: assert value"),
                           new.replace("assert value == 2", "assert True"),
                           new.replace("1, 1", "1, 2"), new.replace("holds", "false && holds")):
                with self.subTest(broken=broken):
                    self.assertFalse(verify(old, broken))
            callback = old.replace("value = 2", "def run(fn=None):\n    if fn: fn()\nvalue = 2")
            callback = callback.replace("\nEND", "\nrun()\nint('2')\nEND")
            stopped = callback.replace("\nrun()", "\ndef stop(): raise SystemExit(0)\nrun(stop)")
            self.assertFalse(verify(callback, stopped))
            self.assertFalse(verify(old.replace("value = 2", "value = 3"), new))

    def test_append_command_requires_existing_and_new_checks(self):
        import integration_gate as gate
        old = 'holds "existing" test -d "$WORK"\n'
        command = 'bash -c \'echo new; exit 7\' >"$WORK/new"\n'
        check = 'check "new result" 7 "new" "$?" "$WORK/new"\n'
        extra = command + check
        with tempfile.TemporaryDirectory() as d:
            a, b = Path(d) / "base", Path(d) / "candidate"
            import shutil
            shutil.copytree(CHECK.parents[1], a, symlinks=True,
                            ignore=shutil.ignore_patterns(".git", "__pycache__"))
            shutil.copytree(a, b, symlinks=True)
            script = Path("templates/review/lib/selftest.sh")
            source = (a / script).read_text()
            prefix = source.split("# suite: tools\n")[0] + "# suite: tools\n"
            finish = "# suite: finish\n" + source.split("# suite: finish\n")[1]
            (a / script).write_text(prefix + old + finish)

            def valid(program):
                (b / script).write_text(prefix + program + finish)
                return gate.verified_revision(a, b, ways["load"], ways["check_workers"],
                                              requested=lambda key: key == "tools", require_replay=True)

            def executions():
                with patch.object(gate.subprocess, "run", wraps=gate.subprocess.run) as called:
                    self.assertTrue(valid(old + extra))
                return sum("run-group" in str(call.args[0]) for call in called.call_args_list)

            self.assertEqual(executions(), 2)
            helper = b / "templates/review/lib/common.sh"
            original = helper.read_bytes()
            helper.write_bytes(original + b"\n# changed installed input\n")
            self.assertEqual(executions(), 3)
            helper.write_bytes(original)
            mode = helper.stat().st_mode
            helper.chmod(mode ^ 0o020)
            self.assertEqual(executions(), 3)
            helper.chmod(mode)
            for hidden in ('false && land "missing"', 'if false; then reviewer_ran "missed"; fi',
                           'false && future_wrapper "skipped"', 'if false; then\n  future_case\nfi'):
                with self.subTest(hidden=hidden):
                    self.assertFalse(valid(old + extra + hidden + "\n"))
            for skipped in ('false && holds "missing" true', 'if false; then holds "missing" true; fi'):
                with self.subTest(skipped=skipped):
                    self.assertFalse(valid(old + extra + skipped + "\n"))
            for broken in (old + extra.replace("exit 7", "exit 6"),
                           old + "if false; then\n" + extra + "fi\n", old + command, extra):
                self.assertFalse(valid(broken), broken)

    def test_changed_message_needs_both_cross_failures(self):
        import shutil
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as d:
            a, b = (Path(d) / 'a', Path(d) / 'b')
            shutil.copytree(CHECK.parents[1], a, symlinks=True, ignore=shutil.ignore_patterns('.git', '__pycache__'))
            shutil.copytree(a, b, symlinks=True)
            script = Path('templates/review/lib/selftest.sh')
            source = (a / script).read_text()
            prefix = source.split('# suite: tools\n')[0] + '# suite: tools\n'
            finish = '# suite: finish\n' + source.split('# suite: finish\n')[1]

            def make(root, body):
                (root / script).write_text(prefix + body + finish)
            old = ('bash "$LIB_DIR/label.sh" >"$WORK/value"\n'
                   'says "value exists" "pending" "$WORK/value"\n'
                   'holds "second check" test -s "$WORK/value"\n')
            new = old.replace('"pending"', '"finished"')
            for root, value, body in ((a, "pending", old), (b, "finished", new)):
                make(root, body)
                (root / script.parent / "label.sh").write_text("echo " + value + "\n")

            def valid():
                return gate.verified_revision(a, b, ways["load"], ways["check_workers"],
                    requested=lambda key: key == "tools", require_replay=True)

            self.assertTrue(valid())
            for broken in (new.replace("holds ", "true "), new.replace("finished", "pen"),
                           new.replace("finished", "pending"), new.replace("test -s", "test -d")):
                make(b, broken)
                self.assertFalse(valid(), broken)
            make(b, new)
            (b / script.parent / "label.sh").write_text("echo pending finished\n")
            self.assertFalse(valid(), "the old check must catch the changed behaviour")

            # Both the message and the exit code must match the actual command.
            for root, message in ((a, "pending"), (b, "finished")):
                (root / script.parent / "label.sh").write_text("echo " + message + "\nexit 3\n")
                body = old.splitlines()[0] + '\ncheck "label" 3 "' + message + '" "$?" "$WORK/value"\n'
                make(root, body)
            self.assertTrue(valid())
            make(b, body.replace(' 3 ', ' 0 '))
            self.assertFalse(valid())

            # A deliberate change in exit status needs both versions of
            # the command, and both tests must reject the opposite version.
            command = b / script.parent / "label.sh"
            command.write_text("echo pending\nexit 0\n")
            changed = body.replace("finished", "pending").replace(" 3 ", " 0 ")
            make(b, changed)
            self.assertTrue(valid())
            command.write_text("echo pending\nexit 4\n")
            self.assertFalse(valid())
            command.write_text("echo pending\nexit 0\n")
            make(b, changed.replace('"$?"', '0'))
            self.assertFalse(valid())
            make(b, changed.replace('check "label"', 'true "label"'))
            self.assertFalse(valid())

    def test_terminal_fixture_keeps_every_check_in_a_real_group(self):
        import integration_gate as gate
        script = CHECK.parents[1] / "templates/review/lib/selftest.sh"
        setup = script.read_text().split("# suite: setup\n")[1].split("# suite: update\n")[0]
        revised = setup.replace("printf 'LANDING = merge", "printf 'LANDING  = merge")
        self.assertNotEqual(setup, revised)
        self.assertEqual(gate.revised_groups({"setup": setup}, {"setup": revised}),
                         {"setup": ["a LANDING line that only looks like one is named"]})
        for rejected in (revised.replace("setup_check ", "other_check "),
                         revised.replace("LANDING  =", "$(true)"),
                         revised.replace("LANDING  =", "x' && false #"),
                         revised.replace("is not LANDING=<level>", "is not"),
                         revised.replace("land.conf", "elsewhere"),
                         revised + "echo ok\n", revised.split("printf 'LANDING  =")[0]):
            self.assertFalse(gate.revised_groups({"setup": setup}, {"setup": rejected}))

    def test_terminal_fixture_is_independent_of_helper_and_path_names(self):
        import integration_gate as gate
        old = ("prepare\nprintf 'SCALE=2\\n' >\"$project/options\"\n"
               'size_check "scale recognized" 0 "valid" "$project"\n')
        new = old.replace("SCALE=2", "SCALE=3")
        self.assertEqual(gate.terminal_fixture(old, new), "scale recognized")
        for suffix in ("\nexit 0", " && true", "\nother_check"):
            self.assertIsNone(gate.terminal_fixture(old + suffix, new + suffix))

    def test_revised_fixture_cannot_bypass_another_condition(self):
        import integration_gate as gate
        def body(val):
            return (f'answer={val}\n[[ "$answer" = after || -d "$WORK" ]] || exit 1\n'
                    f'holds "answer" test "$answer" = {val}')
        for reverse in (False, True):
            def group(val):
                setup, guard, check = body(val).splitlines()
                return {"tools": "\n".join([setup, check, guard] if reverse else [setup, guard, check])}
            self.assertFalse(gate.revised_groups(group("before"), group("after")))

    def test_addition_cannot_bypass_an_existing_check(self):
        import integration_gate as gate
        added = 'mkdir -p tmp\nholds "added" test -d tmp\n'
        for original in ('[[ -d tmp || -f required ]]', 'verify_all',
                         'if [ ! -d tmp ]; then test -f required; fi',
                         'holds "existing" test -d tmp'):
            with self.subTest(original=original):
                self.assertFalse(gate.revised_groups({"tools": original},
                                                     {"tools": added + original}))
        original = 'answer=before\nholds "answer" test "$answer" = before'
        changed = original.replace("holds", added + "holds")
        self.assertEqual(gate.revised_groups({"tools": original}, {"tools": changed}),
                         {"tools": ["added"]})

    def test_changed_file_cannot_hide_a_later_check(self):
        import integration_gate as gate

        def group(value, extra="", tail=""):
            return {"tools": (f'echo "{value}" >"$WORK/log"\n'
                              f'says "text" "{value}" {extra}"$WORK/log"\n' + tail)}

        for tail in ('[[ $(<"$WORK/log") = after || -f "$WORK/required" ]]',
                     'if grep -q before "$WORK/log"; then test -f required; fi',
                     'verify_remaining'):
            with self.subTest(tail=tail):
                self.assertFalse(gate.revised_groups(group("before", tail=tail),
                                                     group("after", tail=tail)))
        self.assertFalse(gate.revised_groups(group("before", "$(probe) "), group("after", "$(probe) ")))
        self.assertEqual(gate.revised_groups(group("before"), group("after")), {"tools": ["text"]})

    def test_intervening_writer_invalidates_a_revised_expectation(self):
        import integration_gate as gate
        for writer in ('printf "full output" >"$WORK/log"', 'echo "full output" >"$WORK/log"', 'reset_log'):
            def body(message):
                return f'echo "{message}" >"$WORK/log"\n{writer}\nsays "text" "{message}" "$WORK/log"'
            with self.subTest(writer=writer):
                self.assertFalse(gate.revised_groups({"tools": body("full output")}, {"tools": body("output")}))

    def test_unchanged_fixture_cannot_excuse_weaker_checks(self):
        import integration_gate as gate
        for line in ('says "text" "full output" "$WORK/log"',
                     'check "status" 0 "full output" $? "$WORK/log"',
                     'never_says "private" "secret" "$WORK/log"'):
            revised = line.replace("full output", "output").replace("secret", "unrelated")
            for setup in ("", 'echo "old" >"$WORK/other"\n'):
                with self.subTest(line=line, setup=setup):
                    self.assertFalse(gate.revised_groups(
                        {"tools": setup + line}, {"tools": setup.replace("old", "new") + revised}))

    def test_revised_group_must_exercise_both_versions(self):
        import integration_gate as gate
        old = 'answer=before\nholds "value read" test "$answer" = before\n'
        new = old.replace("before", "after")
        def plan(source):
            return gate.revised_groups({"review": old}, {"review": source})
        self.assertEqual(plan(new), {"review": ["value read"]})
        for invalid in ("", "exit 0\n" + new, new.replace("test", "echo"),
                        new.replace("holds", "# holds"), new.replace("after", "$(true)"),
                        new.replace("after", "after; exit 0")):
            with self.subTest(source=invalid):
                self.assertFalse(plan(invalid))
        self.assertTrue(gate.completed_assertions(["value read"], "ok    value read\n"))
        for output in ("", "ok    value read later\n", "ok    value read\nok    value read\n"):
            self.assertFalse(gate.completed_assertions(["value read"], output))

    def test_revised_group_uses_fresh_workers_and_requires_both_passes(self):
        import integration_gate as gate
        from shutil import copytree, ignore_patterns
        script = Path("templates/review/lib/selftest.sh")
        with tempfile.TemporaryDirectory() as tmp:
            base, tip = Path(tmp, "base"), Path(tmp, "tip")
            copytree(CHECK.parents[1], base, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            copytree(base, tip, symlinks=True)
            prefix = (base / script).read_text().split("# suite: tools\n")[0]
            finish = (base / script).read_text().split("# suite: finish\n")[1]
            def sample(root, value, expected, enabled=True, extra=""):
                check = f'holds "value read" test "$answer" = {expected}\n'
                if not enabled:
                    check = "if false; then\n" + check + "fi\n"
                (root / script).write_text(prefix + "# suite: tools\nanswer=" + value
                                           + "\n" + extra + check + "# suite: finish\n" + finish)
            def passed():
                return gate.verified_revision(base, tip, ways["load"], ways["check_workers"])
            sample(base, "before", "before")
            sample(tip, "after", "after")
            self.assertTrue(passed())
            for condition in ('[[ "$answer" != before || -d /tmp ]]', 'test "$LINENO" -gt 0'):
                with self.subTest(condition=condition):
                    for root in (base, tip):
                        original = (root / script).read_text().split("# suite: finish\n")[0]
                        (root / script).write_text(original + "# suite: finish\n" +
                                                   condition + " || exit 1\n" + finish)
                    self.assertFalse(passed())
            sample(base, "before", "before")
            sample(tip, "after", "wrong")
            self.assertFalse(passed())
            sample(base, "before", "wrong")
            sample(tip, "after", "after")
            self.assertFalse(passed())
            sample(base, "before", "before", False)
            sample(tip, "after", "after", False)
            self.assertFalse(passed())

            sample(base, "before", "before")
            sample(tip, "before", "before", extra='mkdir -p tmp\nholds "added" test -d "$repository/tmp"\n')
            self.assertTrue(passed())
            guard = 'if [ "$answer" = before ]; then holds "other" true; fi\n'
            sample(base, "before", "before", extra=guard)
            sample(tip, "after", "after", extra=guard)
            self.assertFalse(passed())

            switch = ('if [ "$answer" = before ]; then holds "other" test -d "$WORK"; '
                      'else holds "other" true; fi\n')
            sample(base, "before", "before", extra=switch)
            sample(tip, "after", "after", extra=switch)
            with self.subTest(case="same label on different operations"):
                self.assertFalse(passed())
            sample(base, "before", "wrong")
            sample(tip, "after", "incorrect")
            with patch.object(gate.subprocess, "run", wraps=gate.subprocess.run) as called:
                self.assertFalse(passed())
                workers = [c for c in called.call_args_list if c.args[0][0] == "bash"]
                self.assertEqual(len(workers), 2)

            def example(root, value, code):
                body = (f'echo "{value}" >"$WORK/log"\n'
                        'grep -q old "$WORK/log"\n'
                        f'check "status" {code} "{value}" $? "$WORK/log"\n'
                        f'says "text" "{value}" "$WORK/log"\n')
                (root / script).write_text(prefix + "# suite: tools\n" + body + "# suite: finish\n" + finish)
            example(base, "old output", 0)
            example(tip, "new output", 1)
            with self.subTest(case="updated setup and expected message"):
                self.assertTrue(passed())
            with self.subTest(case="inserted call replaces previous command status"):
                source = (base / script).read_text()
                (tip / script).write_text(source.replace('check "status"', 'holds "exists" test -f "$WORK/log"\ncheck "status"'))
                self.assertFalse(passed())
            with self.subTest(case="same label in two branches"):
                for root, value in ((base, "first"), (tip, "second")):
                    body = (f'echo "{value}" >"$WORK/log"\n'
                            'if grep -q first "$WORK/log"; then\n'
                            f'  says "match" "{value}" "$WORK/log"\n'
                            'else\n'
                            '  says "match" "second" "$WORK/log"\nfi\n')
                    (root / script).write_text(prefix + "# suite: tools\n" + body + "# suite: finish\n" + finish)
                self.assertFalse(passed())
            for body in ('if [ "$answer" = before ]; then [ -d "$WORK" ] || exit 1; else true; fi',
                         'probe() {\n if [ "$answer" = before ]; then\n  test -d "$WORK" || exit 1\n fi\n}\nprobe'):
                with self.subTest(case=body):
                    sample(base, "before", "before", extra=body+"\n")
                    sample(tip, "after", "after", extra=body+"\n")
                    self.assertFalse(passed())
            with self.subTest(case="standalone shell assertion disabled by setup"):
                branch = 'if [ "$answer" = before ]; then [ -d "$WORK" ] || exit 1; fi\n'
                sample(base, "before", "before", extra=branch)
                sample(tip, "after", "after", extra=branch)
                self.assertFalse(passed())
            with self.subTest(case="inactive revision beside unchanged assertion"):
                for root, value in ((base, "first"), (tip, "second")):
                    body = ('echo "text" >"$WORK/log"\nif false; then\n'
                            f'  says "match" "{value}" "$WORK/log"\nfi\n'
                            'says "match" "text" "$WORK/log"\n')
                    (root / script).write_text(prefix + "# suite: tools\n" + body + "# suite: finish\n" + finish)
                self.assertFalse(passed())
            import subprocess
            from contextlib import redirect_stderr
            import io
            sample(base, "before", "wrong")
            sample(tip, "after", "after")
            execute = subprocess.run
            def unavailable(*args, **kwargs):
                if args[0][0] == "bash" and "after" in Path(args[0][1]).read_text().split("answer=")[-1][:6]:
                    raise subprocess.TimeoutExpired("candidate", 2)
                return execute(*args, **kwargs)
            with patch.object(gate.subprocess, "run", side_effect=unavailable), redirect_stderr(io.StringIO()) as out:
                self.assertFalse(passed())
                self.assertIn("original tools", out.getvalue())
                self.assertIn("candidate tools", out.getvalue())

    def test_runner_cannot_drop_declared_body(self):
        import integration_gate as gate
        import shutil
        base = CHECK.parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            for name in ("selftest.sh", "selftest_groups.py"):
                shutil.copy2(base / "templates/review/lib" / name, lib)
            shutil.copytree(base / "tools", root / "tools", ignore=shutil.ignore_patterns("__pycache__"))
            runner = lib / "selftest_groups.py"
            original = runner.read_text()
            runner.write_text(original + "\n# note\n")
            gate.verify_runner(base, root)
            for change in ("jobs.pop(next(iter(jobs)))", "jobs[next(iter(jobs))] = 'true'"):
                runner.write_text(original.replace("    return jobs\n", "    " + change + "\n    return jobs\n"))
                with self.assertRaises(ValueError):
                    gate.verify_runner(base, root)

            for before, after in (('+ body +', '+ "" +'), ('run_groups(pending,', 'run_groups(pending[1:],'),
                                  ('result = attempt(group,', 'result = True if group == order[0] else attempt(group,'),
                                  ('passed = passed and result', 'passed = True'),
                                  ('if STOP.is_set() or result.returncode or', 'if False and result.returncode or'),
                                  ('        return pending', '        return []'),
                                  ('        return pending', '        return pending[:1] if len(pending) < len(order) else pending'),
                                  ('        return pending', '        return [] if len(pending) == 1 else pending'),
                                  ('        return pending', '        return [] if os.getenv("SELFTEST_PASS") and len(pending) == 1 else pending'),
                                  ('        return pending', '        return [] if pending == ["review-harness"] else pending'),
                                  ('def outstanding(order, cache, environment, *, completed=None):',
                                   'def outstanding(order, cache, environment, *, completed=None):\n    return order[1:]'),
                                  ('def attempt(group, parent, cache, environment, key, acquire):',
                                   'def attempt(group, parent, cache, environment, key, acquire):\n    return True')):
                with self.subTest(edit=after):
                    self.assertIn(before, original)
                    runner.write_text(original.replace(before, after))
                    with self.assertRaises(ValueError):
                        gate.verify_runner(base, root)

    def test_selftest_inventory_tracks_operations_multiplicity_and_control(self):
        with tempfile.TemporaryDirectory() as tmp:
            script = Path(tmp, "templates/review/lib/selftest.sh")
            script.parent.mkdir(parents=True)

            def inventory(source):
                script.write_text(source)
                return ways["cases_of"](tmp)

            def lost(before, after):
                return set(ways["lost_cases"](inventory(before), inventory(after)))

            check = 'holds "same name" test -s "$file"\n'
            code = "python3 - <<'PYTHON'\ndef f():\n    return True\nassert f()\nPYTHON\n"
            for prefix in ("\r", "\v", "# comment " + chr(92) + "\nreturn 0\n"):
                with self.subTest(prefix=prefix):
                    self.assertTrue(lost(check, prefix + check))
            first = "# part: first\nvalue=one\n"
            second = "# part: second\nvalue=two\n"
            self.assertTrue(lost("# suite: fixtures\n" + first + second + check,
                                 "# suite: fixtures\n" + second + first + check))
            nested = 'value="$(printf "%s" "begin\n# run\nend")"\n'
            self.assertTrue(lost(nested, nested.replace("# run", "# skip")))
            numbered = 'if (( LINENO == 1 )); then\n' + check + 'fi\n'
            self.assertTrue(lost(numbered, "# shifted\n" + numbered))
            for code_read in ("$?", "${?}", "${PIPESTATUS[0]}"):
                setup = "# suite: fixtures\nfalse\n"
                group = '# suite: tools\nif [ "' + code_read + '" -ne 0 ]; then\n' + check + 'fi\n'
                self.assertTrue(lost(setup + group, setup + 'says "added" yes\n' + group))
            for setup in ("# suite: tools\nfalse\n", "# suite: tools\n"):
                body = '# part: triage\nif [ "$?" -ne 0 ]; then\n' + check + 'fi\n'
                self.assertTrue(lost(setup + body, setup + 'says "added" yes\n' + body))
            for split in ("", "# part: first\n"):
                setup = "# suite: tools\n" + split + "false\n"
                finish = '# suite: finish\nif [ "$?" -ne 0 ]; then\n' + check + 'fi\n'
                self.assertTrue(lost(setup + finish, setup + 'says "added" yes\n' + finish))
            for expression in ("${x// /}", "${x# }", "${x% }"):
                before = 'x="a b"\nif [ ' + expression + ' = ab ]; then\n' + check + 'fi\n'
                with self.subTest(expression=expression):
                    self.assertTrue(lost(before, before.replace(expression, expression.replace(" ", "  "))))
            for marker in ("# part: first step", "# suite: first step", "# part: name "):
                one = marker + "\nenabled=0\n"
                two = marker.replace("first", "second").replace("name", "other") + "\nenabled=1\n"
                tail = "# part: observed\nif [ $enabled = 1 ]; then\n" + check + "fi\n"
                with self.subTest(marker=marker):
                    self.assertTrue(lost(one + two + tail, two + one + tail))
            section = "# suite: fixtures\n" + check
            for indent in ("", "  "):
                hidden = (indent + "# part: inserted\nreturn 0\n" +
                          indent + "# suite: fixtures\n")
                with self.subTest(indent=indent):
                    self.assertTrue(lost(section, hidden + section))
            guard = "if [ $# -eq 0 ]; then\n" + check + "fi\n"
            for before, after in (
                (code, code.replace("assert f()", "    assert f()")),
                (guard, guard.replace("-eq", "-lt")),
                (check, check + 'holds "extra" printf -v FAILURES 0\n'),
                (check, check + 'holds "extra" exit 0\n'),
                (check, check + 'holds "extra" eval true\n'),
            ):
                with self.subTest(after=after):
                    self.assertTrue(lost(before, after))
            status = 'holds "result" test "$?" -eq 0\n'
            self.assertTrue(lost(status, 'holds "new" true\n' + status))
            self.assertTrue(lost(check, '# hidden\r' + check))
            for altered in ('"exit" 0\n' + check, 'builtin "return" 0\n' + check,
                            'set -- true\n' + check, 'holds "new" true && exit 0\n' + check, "continue\n" + check, "break\n" + check, ": '\n" + check + "'\n", "false &&\n" + check, "true ||\n" + check, 'holds "same name" true\n', 'if false; then\n' + check + 'fi\n',
                            'cat <<EOF\n' + check + 'EOF\n', 'exit 0\n' + check,
                            'unused() {\n' + check + '}\n'):
                self.assertIn("same name", lost(check, altered))
            self.assertIn("same name", lost(check * 2, check))
            self.assertFalse(lost(check, check + 'says "new" yes\n'))
            for operand in ('"x"', "'x'", 'plain', '"$file"'):
                line = 'holds "first" test -n ' + operand
                with self.subTest(operand=operand):
                    self.assertTrue(lost(line + ' # note\n' + check,
                                         line + '# && continue\n' + check))
            self.assertFalse(lost(check, '# comment\n' + check.rstrip() + ' # note\n'))
            other = 'says "new" yes\n'
            conditional = "if false\nthen\n" + check + "fi\n"
            injected = "never_says extra unexpected /dev/null\n"
            heredoc = "cat <<EOF\ndata\nEOF\n" + check
            for opening, closing in [("value='a", "b'"), ('value="a', 'b"'),
                                     ("value=$(cat <<'END'", "END\n)")]:
                before = opening + "\n" + closing + "\n" + check
                for extra in ("# part: hidden", "# data", "", "    ", "says extra yes"):
                    with self.subTest(opening=opening, extra=extra):
                        after = opening + "\n" + extra + "\n" + closing + "\n" + check
                        self.assertTrue(lost(before, after))
            continuation = chr(92) + "\n"
            quoted = "cat <<'EOF'\ndata\nEOF\n" + check
            hash_word = 'true "#" ' + continuation + "\n" + check
            condition = "if test 'abc' = abc; then\n" + check + "fi\n"
            for before, after in (
                (quoted, quoted.replace("\nEOF", "\nE" + continuation + "OF")),
                (hash_word, hash_word.replace("\n\n", "\n")),
                (condition, condition.replace("'abc'", "'ab" + continuation + "c'")),
            ):
                with self.subTest(after=after):
                    self.assertTrue(lost(before, after))
            continued = "if true ||\nfalse; then\n" + check + "fi\n"
            for before, after in (
                (heredoc, heredoc.replace("\nEOF\n", "\nEOF \n")),
                (continued, continued.replace("false;", injected + "false;")),
                (continued, continued.replace("false;", "# part: inserted\n" + injected + "false;")),
            ):
                with self.subTest(after=after):
                    self.assertTrue(lost(before, after))
            self.assertTrue(lost(conditional, conditional.replace("then", injected + "then")))
            quoted = 'holds "condition" test "$value" "=" "yes"\n'
            self.assertTrue(lost(quoted, quoted.replace('" "', '""')))
            guarded = 'if [ ! -d tmp ]; then\n' + check + 'fi\n'
            self.assertTrue(lost(guarded, 'mkdir -p tmp\n' + guarded + other))
            self.assertTrue(lost(check, 'mkdir -p tmp\n' + check + other))
            self.assertTrue(lost(check + other, other + check))
            self.assertIn("same name", lost(check, check.replace('"$file"', "'$file'")))
            wrapper = 'ship() {\n check "$1" 0 "ok" $? "$log"\n}\n'
            call = 'INPUT="a b" \\\n  ship "confirm refusal" 7 "wrong file" pr\n'
            self.assertIn("confirm refusal", lost(wrapper + call, wrapper))
            self.assertFalse(lost(wrapper + call, wrapper + call.replace("\\\n", " ")))
            branch = 'if test -f "$path"; then\n echo "ok    created file"\nfi\n'
            self.assertIn("created file", lost(branch, ""))
            self.assertIn("created file", lost(branch, branch.replace("-f", "-d")))
            self.assertIn("part: first", lost("# part: first\n" + check + 'says "x" y\n',
                                              "# part: first\nexit 0\n" + check + 'says "x" y\n'))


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
            case = "readable output"
            display = 'check "readable output" 0 "ready" 0 "$WORK/report"\n'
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
                for broken in ("", "false &&\n" + display, display.replace("ready", "wrong")):
                    test.write_text(broken)
                    self.assertIn(case, gate(str(root), reason, progress, cache)[0])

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
                check("documentation only", [candidate])
                self.assertEqual(len(calls[0][1]), len(runpy.run_path(str(CHECK.with_name("faults.py")))["FAULTS"]))
                self.assertFalse((work / "base-faults").exists())
                # Change text probes first. A library edit can already
                # invalidate every project probe before common.sh changes.
                target = candidate / "AGENTS.md"
                target.write_bytes(target.read_bytes() + b"\nMore guidance.\n")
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
                updater = candidate / "templates/review/lib/common.sh"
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

    def test_moving_imports_or_bindings_requires_full_pass(self):
        new = SOURCE.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        for line in ('import shlex', 'import os'):
            moved = new.replace(line + '\n', '', 1) + '\n' + line + '\n'
            self.assertIsNone(self.plan(SOURCE, moved))
        reordered = new.replace('import ast\nimport shlex', 'import shlex\nimport ast')
        self.assertIsNone(self.plan(SOURCE, reordered))

    def test_factory_cannot_pass_a_shared_object_to_a_callback(self):
        old = """shared = []
def build(items):
    def scenario(world):
        pass
    return scenario
def other(world): assert not shared
WAYS = {'a':build(shared),'b':other}
"""
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp)/"old.py", Path(tmp)/"new.py"
            for registry in ("{'a':build(shared),'b':other}",
                             "{**{k:build(v) for k,v in [('a',shared)]},'b':other}",
                             "{'a':build(1),'b':other,'c':lambda w: build(shared)(w)}"):
                source = old.split("WAYS = ")[0] + "WAYS = " + registry
                before.write_text(source)
                after.write_text(source.replace("pass", "items.append(1)"))
                self.assertIsNone(ways["changed_ways"](str(before), str(after),
                                                      runpy.run_path(str(before))["WAYS"]))

    def test_factory_repeats_siblings_and_indirect_callers(self):
        source = """def build(limit):
    def scenario(world):
        assert limit > 0
    return scenario
def other(world): pass
WAYS = {'a':build(1),'b':build(2),'c':other}
"""
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp)/"old.py", Path(tmp)/"new.py"
            def plan(old, new):
                before.write_text(old)
                after.write_text(new)
                return ways["changed_ways"](str(before), str(after),
                                            runpy.run_path(str(before))["WAYS"])

            changed = source.replace("> 0", "> 1")
            self.assertEqual(plan(source, changed), ["a", "b"])
            linked = source.replace("WAYS =", "def wrapper(world): build(0)(world)\nWAYS =")
            linked = linked.replace("'c':other", "'c':wrapper")
            self.assertEqual(plan(linked, linked.replace("> 0", "> 1")), ["a", "b", "c"])
            alias = source.replace("WAYS =", "factory = build\nWAYS =")
            self.assertIsNone(plan(alias, alias.replace("> 0", "> 1")))
            for edit in (source.replace("def scenario", "print(1)\n    def scenario"),
                         source.replace("> 0", "> len(__file__)"),
                         source.replace("build(1)", "str(build(1))")):
                self.assertIsNone(plan(source, edit))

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
            copy_gate_inputs(root)
            gate = ways['gate']
            from unittest.mock import Mock
            cmd = Mock()
            controls = []
            def probe(tree, faults, check, progress, phase, shared, changed, clean, history, deferred, original):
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
            copy_gate_inputs(root)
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

    def test_only_the_original_fault_uses_the_retained_scenario(self):
        prove = ways["prove"]
        old = {"same": ("login", "first.sh", "ok", "bad"),
               "updated": ("login", "second.sh", "ok", "bad")}
        current = dict(old, updated=("login", "second.sh", "ok", "different"),
                       new=("login", "third.sh", "ok", "bad"))
        calls = []

        def observe(command, names, fd, target, control, original_fault):
            calls.append((target, original_fault))
            return 0

        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp), \
                patch.dict(prove.__globals__, run_candidate=observe, broken=lambda *_: tmp):
            self.assertFalse(prove(tmp, current, clean_ways={"login"}, original_faults=old))
        self.assertCountEqual(calls, [("first.sh", True), ("second.sh", False), ("third.sh", False)])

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
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, HOME=tmp):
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
                self.assertEqual(confirmed, set())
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
            seen.clear()
            shared = set()
            with patch.dict(ways["prove"].__globals__, run_candidate=run):
                for name, fault in faults.items():
                    self.assertEqual(ways["prove"](tmp, {name: fault}, shared=shared), [])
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
                # Changing only the injected failure must repeat both missed
                # probes, without repeating the identical successful control.
                self.assertEqual(["probe" if "pass_fds" in call.kwargs else "control"
                                  for call in called.call_args_list],
                                 ["control", "probe", "control", "probe", "probe", "probe"])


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

    def test_retry_uses_only_completed_controls_from_the_same_run(self):
        controls = ways["failed_controls"]
        calls = []
        def child(command, selected, **options):
            calls.append((list(command), list(selected)))
            if len(calls) in (1, 3):
                options["passed_controls"].add("ok")
                options["confirmed"].add("bad")
                return 1
            return 0
        with tempfile.TemporaryDirectory() as work, patch.dict(controls.__globals__, run_candidate=child):
            args = ["python", "check", "--standards", "root"]
            for original in (args, args + ["--only", "ok", "--only", "bad"]):
                progress = Path(work, str(len(calls)))
                request = progress, "candidate checker", original, ["ok", "bad"]
                self.assertEqual(controls(*request, set()), {"bad"})
                self.assertFalse(controls(*request, set()))
                self.assertEqual(calls[-1], (args + ["--only", "bad"], ["bad"]))
                self.assertFalse(controls(*request, set()))
            self.assertEqual(len(calls), 4)

    def test_unknown_coverage_retries_the_original_command(self):
        controls = ways["failed_controls"]
        calls = []
        def run(command, names, passed_controls, **options):
            calls.append((command, list(names)))
            passed_controls.add("a")
            return int(len(calls) == 1)
        with tempfile.TemporaryDirectory() as work, patch.dict(controls.__globals__, run_candidate=run):
            cmd = ["python", "checker", "--standards", "."]
            args = work, "candidate checker", cmd, ["a", "b"]
            self.assertTrue(controls(*args, allow_subset=False))
            self.assertFalse(controls(*args, allow_subset=False))
            self.assertEqual(calls, [(cmd, ["a", "b"])] * 2)

    def test_interrupted_child_retains_finished_controls_but_never_a_full_verdict(self):
        import json
        from types import SimpleNamespace
        controls = ways["failed_controls"]
        for completed, expected in ((["a"], ["b"]), (("a",), ["b"]), (["a", "a"], ["a", "b"]),
                                    (["outside"], ["a", "b"]), (["a", "b"], ["a", "b"])):
            with self.subTest(completed=completed), tempfile.TemporaryDirectory() as work:
                def interrupted(command, **options):
                    Path(command[3]).with_suffix(".partial").write_text(json.dumps(completed))
                    if isinstance(completed, tuple):
                        return SimpleNamespace(returncode=1)
                    raise KeyboardInterrupt
                def resume(command, **options):
                    self.assertEqual(command[5:], ["--only", "b"] if expected == ["b"] else [])
                    Path(command[3]).write_text(json.dumps([expected, []]))
                    return SimpleNamespace(returncode=0)
                args = work, "candidate checker", [sys.executable, "checker"], ["a", "b"]
                with patch("subprocess.run", side_effect=interrupted):
                    if isinstance(completed, tuple):
                        self.assertTrue(controls(*args))
                    else:
                        with self.assertRaises(KeyboardInterrupt):
                            controls(*args)
                with patch("subprocess.run", side_effect=resume) as child:
                    self.assertFalse(controls(*args))
                    child.assert_called_once()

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
                if not options["env"].get("STANDARDS_RETRY_FIRST"):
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

    def test_linked_candidate_never_publishes_outer_pass(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            report = root / "report"
            report.write_text("pass")
            target = root / "external"
            target.write_text("before")
            def unpack(head, folder):
                (folder / "AGENTS.md").symlink_to(target)
            with patch.object(stack, "ROOT", root), patch.object(stack, "output") as output, \
                    patch.object(stack, "rev", side_effect=lambda name: name), \
                    patch.object(stack, "tree", side_effect=lambda name: name), \
                    patch.object(stack, "unpack", unpack), patch("platform.platform", return_value="test"), \
                    patch("subprocess.run") as launch:
                output.side_effect = lambda *args: "" if "status" in args else "."
                stack.gate("tip", report)
                target.write_text("after")
                stack.gate("tip", report)
                self.assertEqual(launch.call_count, 2)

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
                                 ["tip", "tip", "tip", "other", "other", "other"])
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

class MixedReaderPlan(unittest.TestCase):
    def test_next_comparison_uses_the_installed_driver_and_reports_worker_failures(self):
        from shutil import copytree, ignore_patterns
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "installed")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            installed = runpy.run_path(str(root / "tools/whole-way.py"))
            gate = installed["gate"]
            batches = []
            def record(tree, faults, *args):
                batches.append((Path(tree), set(faults)))
                return []
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=record):
                self.assertEqual(gate(str(root)), [])
                expected = runpy.run_path(str(root / "tools/faults.py"))["FAULTS"]
                self.assertTrue(expected)
                self.assertEqual(batches, [(root, set(expected))])
                with patch.dict(gate.__globals__, try_all=lambda *_: [("sample", "red", [])]):
                    self.assertIn("sample: red", gate(str(root)))
                (root / "tools/integration_gate.py").write_text("raise RuntimeError('broken driver')")
                with self.assertRaisesRegex(RuntimeError, "broken driver"):
                    gate(str(root))

    def test_same_installed_project_does_not_repeat_candidate_control(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            with (root / "tools/whole-way.py").open("a") as out:
                out.write("\n# isolated edit\n")
            control = "stops: failed /qa"
            runs = []
            def controls(progress, phase, command, names, *args):
                runs.extend((phase, name) for name in names)
                return set()
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=lambda *args: [],
                            changed_ways=lambda *a, **k: [control], failed_controls=controls,
                            run_candidate=lambda *a, **k: 0):
                self.assertFalse(gate(str(root)))
            self.assertEqual([phase for phase, name in runs if name == control], ["candidate checker"])

    def test_completed_base_controls_reach_probes_without_progress_directory(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            with (root / "tools/whole-way.py").open("a") as out:
                out.write("\n# changed checker\n")
            passed, credited = set(), set()
            def controls(progress, phase, command, names, *args):
                if phase == "base faults clean":
                    passed.update(names)
                return set()
            def record(tree, faults, check, progress, phase, shared, separate, clean, *args):
                if phase == "base faults":
                    credited.update(clean)
                return []
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=record,
                            changed_ways=lambda *a, **k: None, failed_controls=controls,
                            run_candidate=lambda *a, **k: 0):
                self.assertFalse(gate(str(root)))
            self.assertTrue(passed)
            self.assertTrue(passed <= credited, passed - credited)

    def test_test_only_edit_preserves_candidate_and_skips_duplicate_project_batch(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            calls = []
            def record(tree, faults, *args):
                calls.append((Path(tree), set(faults)))
                return []
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=record,
                            run_candidate=lambda *a, **k: 0):
                for name in ("integration_gate.py", "test_check_reach.py", "check_workers.py"):
                    with (root / "tools" / name).open("a") as out:
                        out.write("\nraise RuntimeError('candidate controlled the gate')\n" if name == "integration_gate.py"
                                  else "\n# another test or helper edit\n")
                    calls.clear()
                    self.assertFalse(gate(str(root)))
                    faults = runpy.run_path(str(root / "tools/faults.py"))["FAULTS"]
                    self.assertTrue(faults)
                    self.assertEqual(calls[-1], (root, set(faults)))
                    self.assertEqual(len(calls), 1, name)
                helper = root / "tools/check_workers.py"
                with helper.open("a") as out:
                    out.write("\ndef capacity(): return 1\n")
                calls.clear()
                self.assertFalse(gate(str(root)))
                self.assertEqual(len(calls), 2)
                self.assertEqual(calls[-1], (root, set(faults)))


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

    def test_changed_command_discovery_prevents_shared_mutation_credit(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp, "candidate.py")
            path.write_text(SOURCE.replace("def command_spans(text):",
                                          'def command_spans(text):\n    yield "example.sh --new"'))
            self.assertIsNone(ways["changed_ways"](CHECK, path, ways["WAYS"], sharing=True))

    def test_revised_callback_must_detect_the_same_fault(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            (root / "tools" / CHECK.name).write_text(SOURCE + """
prior = WAYS["stops: no review"]
WAYS["previous"] = prior
def replacement(world):
    return prior(world)
WAYS["stops: no review"] = replacement
REVISED_WAYS = {"stops: no review": "previous"}
""")
            seen = []
            def observe(tree, faults, check, progress, phase, shared, separate, *args):
                for name, fault in faults.items():
                    if fault[0] == "stops: no review":
                        seen.append((phase, args[-1].get(name) == fault))
                return []
            with patch.dict(gate.__globals__, cases_of=lambda *_: {}, prove=observe,
                            try_all=lambda *_: [], run_candidate=lambda *a, **k: 0):
                self.assertFalse(gate(str(root)))
            self.assertEqual(set(seen), {("base faults", True), ("candidate faults", False)})

    def test_changed_discovery_repeats_only_text_and_shares_only_shell_mutations(self):
        from shutil import copytree, ignore_patterns
        gate = ways["gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp, "candidate")
            copytree(CHECK.parents[1], root, symlinks=True, ignore=ignore_patterns(".git", "__pycache__"))
            (root / "tools" / CHECK.name).write_text(SOURCE.replace(
                "def command_spans(text):", 'def command_spans(text):\n    yield "example.sh --new"'))
            controls, sharing = [], []
            def observe(tree, faults, check, progress, phase, shared, separate, *args):
                eligible = {row[0] for row in faults.values()} - separate if shared is not None else set()
                self.assertEqual(eligible, ways["SHELL_PROBES"])
                sharing.append(ways["TEXT_WAY"] in eligible)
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
