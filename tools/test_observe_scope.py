"""Check which scripts a source assertion covers, without running a candidate."""
import ast
from pathlib import Path
import runpy
from textwrap import indent
import unittest

observer = runpy.run_path(str(Path(__file__).with_name("observe_checks.py")))
source_guards = observer["source_guards"]


def scenario(body):
    return ast.parse("def check(world):\n    for name in scripts:\n" + body).body[0]


def checks(body):
    return source_guards(scenario(body))


ALL = '        assert valid(name)'
MATCH = '''        match name:
            case _:
                assert valid(name)'''


class RevisedEdits(unittest.TestCase):
    def test_revised_settings_require_effect_and_original_assertion(self):
        def task(limit):
            return ast.parse(f"""def check(world):
    world.settings(LIMIT="{limit}")
    goes("the landing", world.land())
""").body[0]

        edit = observer["setting_edit"]({"LIMIT": "98"})
        effect = observer["settings_effect"]
        before = b"LIMIT=99"
        after = b"LIMIT=98"
        self.assertTrue(effect(before, after, edit))
        for text in (before, b"", b"OTHER=98", b"LIMIT=98\\n LIMIT=99"):
            self.assertFalse(effect(before, text, edit))
        self.assertFalse(effect(b'LIMIT="98" # old', after, edit))
        self.assertIsNone(observer["setting_edit"]({"LIMIT": "98 # note"}))
        verify = observer["verified_edits"]
        self.assertFalse(verify(task(99), task(98), []))
        changed = task(98)
        changed.body.pop()
        self.assertTrue(verify(task(99), changed, [(*edit, 2, True)]))
        self.assertFalse(observer["preserves_steps"](task(99), changed))

    def test_revised_qa_needs_the_new_report_and_the_same_case(self):
        def task(note, case="TC-001"):
            data = [dict(case=case, what=note)]
            return ast.parse(f"def scenario(world): world.qa({data!r}); world.merge()").body[0]

        edit = observer["qa_edit"]([dict(case="TC-001", what="new")])
        verify = observer["verified_edits"]
        for events in ([], [(*edit, 1, False)], [(*edit, 2, True)]):
            self.assertFalse(verify(task("old"), task("new"), events))
        self.assertFalse(verify(task("old"), task("new", "TC-002"), [(*edit, 1, True)]))
        self.assertTrue(verify(task("old"), task("new"), [(*edit, 1, True)]))

    def test_same_line_cannot_reuse_an_earlier_effect(self):
        def task(last):
            return ast.parse(f'def run(world): world.put("src/app", "two"); world.land(); '
                             f'world.put("src/app", "{last}"); world.land()').body[0]

        verify = observer["verified_edits"]
        first = ("src/app", b"two", 1, True)
        same = (*first[:3], False)
        for calls in ([first], [first, same]):
            self.assertFalse(verify(task("three"), task("two"), calls))
        self.assertTrue(verify(task("three"), task("later"),
                               [first, ("src/app", b"later", 1, True)]))

    def test_second_write_needs_its_own_effect(self):
        def task(first, second):
            return ast.parse(f"""def again(world):
    world.put("src/app.txt", "{first}")
    world.land()
    world.put("src/app.txt", "{second}")
    world.put("src/more.txt", "more")
    world.land()
""").body[0]

        before = task("two", "three")
        app = "src/app.txt"
        other = ("src/more.txt", b"more", 5, True)
        first = (app, b"two", 2, True)
        second = (app, b"later", 4, True)
        verify = observer["verified_edits"]
        for observed in ([first, other], [second, other], [first, other, (app, b"later", 5, True)]):
            self.assertFalse(verify(before, task("two", "later"), observed))
        self.assertFalse(verify(before, task("three", "three"), [(app, b"three", 2, True), other]))
        existing = (*first[:3], False)
        self.assertTrue(verify(before, task("two", "later"), [existing, second, other]))
        self.assertFalse(verify(before, task("two", "later"), [existing, (*second[:3], False)]))
        self.assertFalse(verify(before, task("changed", "three"),
                                [(app, b"changed", 2, False), (app, b"three", 4, True)]))
        self.assertFalse(verify(before, task("three", "three"),
                                [(app, b"three", 2, True), (app, b"three", 4, False)]))
        changed = task("two", "later")
        self.assertTrue(verify(before, changed, [first, second, other]))
        self.assertTrue(observer["preserves_steps"](before, changed))


class SourceScope(unittest.TestCase):
    def test_move_into_one_case(self):
        self.assertTrue(checks(ALL) - checks(MATCH.replace('case _', 'case "land.sh"')))

    def test_guard_limits_the_same_case(self):
        self.assertTrue(checks(MATCH) - checks(MATCH.replace('case _', 'case _ if selected(name)')))

    def test_earlier_case_intercepts_files(self):
        earlier = MATCH.replace('case _', 'case "other.sh": pass\n            case _')
        self.assertTrue(checks(MATCH) - checks(earlier))

    def test_extra_assertion_preserves_scope(self):
        extra = MATCH.replace('assert valid', 'assert name\n                assert valid')
        self.assertFalse(checks(MATCH) - checks(extra))


def detection(extra):
    def probe(block):
        return scenario("        found = search(name)\n" + indent(block, "        ")
                        + "\n        if found: raise Broken(name)")
    return source_guards(probe(extra), probe(""))


class SourceBindings(unittest.TestCase):
    def test_external_state_is_shared_across_different_names(self):
        check = "        if os.path.exists('flag'): raise Broken(name)"
        before = scenario(check)
        for extra in ("Path('flag').unlink(missing_ok=True)", "clear_state()",
                      "if clear_state(): pass", "def helper(x=clear_state()): pass"):
            with self.subTest(extra=extra):
                after = scenario("        " + extra + "\n" + check)
                self.assertTrue(source_guards(before) - source_guards(after, before))


    def test_only_plain_builtin_type_guards_preserve_inputs(self):
        before = scenario(ALL)
        for expr, safe in (("isinstance(name, str)", True),
                           ("isinstance(discard(name), str)", False),
                           ("isinstance(name, Custom)", False),
                           ("isinstance(name, str, **discard(name))", False),
                           ("isinstance(name, str) or discard(name)", False)):
            with self.subTest(expr=expr):
                after = scenario("        assert " + expr + "\n" + ALL)
                original = source_guards(before)
                self.assertTrue(original - source_guards(after, before))
                self.assertEqual(not (original - source_guards(after, before, {"str", "isinstance"})), safe)

    def test_type_guard_cannot_shadow_builtins(self):
        def normal(text):
            assert isinstance(text, str)

        def shadow(text, isinstance):
            assert isinstance(text, str)

        trusted = observer["type_builtins"]
        self.assertTrue({"str", "isinstance"} <= trusted(normal))
        self.assertNotIn("isinstance", trusted(shadow))
        with unittest.mock.patch.dict(normal.__globals__, {"str": int}):
            self.assertNotIn("str", trusted(normal))

    def test_rebound_result_before_check(self):
        for block in ("for found in [None]: pass",
                      "with suppress_result() as found: pass",
                      "try: read()\nexcept ValueError as found: pass",
                      "match None:\n    case found: pass",
                      "match {}:\n    case {**found}: pass",
                      "match []:\n    case [*found]: pass"):
            with self.subTest(block=block):
                self.assertTrue(detection("") - detection(block))

    def test_diagnostics_cannot_be_discarded_in_place(self):
        for block in ("found.clear()", "discard(found)", "if selected(name): found.pop()",
                      "if found.clear(): pass", "while discard(found): break",
                      "selected(name) and found.clear()", "found.clear() if selected(name) else None", "assert not found.clear()",
                      "[found.clear() for _ in items]", "if (discard(found),): pass"):
            with self.subTest(block=block):
                self.assertTrue(detection("") - detection(block))

    def test_deferred_code_can_mutate_inputs_at_definition_or_consumption(self):
        for block in ("(item for item in (found.clear() or ()))",
                      "(lambda value=found.clear(): value)",
                      "tuple(found.clear() for _ in items)",
                      "(lambda: found.clear())()",
                      "def helper(arg=found.clear()): pass",
                      "@discard(found)\ndef helper(): pass",
                      "class C:\n    found.clear()"):
            with self.subTest(block=block):
                self.assertTrue(detection("") - detection(block))

    def test_existing_binding_changes_value(self):
        before = detection("for found in results: pass")
        self.assertTrue(before - detection("for found in [None]: pass"))

    def test_independent_loop_preserves_result(self):
        self.assertFalse(detection("") - detection("for other in results: assert other"))


def callback(*steps):
    return ast.parse("def check(world):\n    " + "\n    ".join(steps)).body[0]


class DiagnosticText(unittest.TestCase):
    def tree(self, line):
        return observer["comparison_tree"]("def check(world):\n    " + line).body[0]

    def test_local_rename_preserves_the_operation_and_value_flow(self):
        before = self.tree('result = world.land(); goes("land", result)')
        kept = observer["preserves_steps"]
        self.assertTrue(kept(before, self.tree('outcome = world.land(); goes("land", outcome)')))
        for changed in ['outcome = None; goes("land", outcome)',
                        'outcome = world.land(); goes("land", result)',
                        'world = world.land(); goes("land", world)',
                        'outcome = world.land(); outcome = None; goes("land", outcome)']:
            self.assertFalse(kept(before, self.tree(changed)), changed)
        for reader in ['locals()', 'vars()', 'lambda: external', 'builtins.locals().get("result")',
                       'read_names()', 'sys._getframe().f_locals']:
            first = self.tree(f'result = world.land(); goes("land", {reader})')
            other = self.tree(f'outcome = world.land(); goes("land", {reader})')
            self.assertFalse(kept(first, other))

    def test_only_diagnostic_wording_can_change(self):
        for old, new in [('raise Broken(f"old {value!r}")', 'raise Broken(f"new {value!r}")'),
                         ('assert ready, "old"', 'assert ready, "new"'),
                         ('raise AssertionError("old")', 'raise AssertionError("new")')]:
            before, after = self.tree(old), self.tree(new)
            self.assertTrue(observer["preserves_steps"](before, after))
            self.assertEqual(ast.dump(before), ast.dump(after))

    def test_message_inputs_and_intercepted_errors_must_still_match(self):
        for line in ['raise Broken(f"{old()}")', 'raise Broken(f"{value:old}")',
                     'raise Broken("old".join(errors))', 'assert old, "reason"',
                     'goes("old", world.run())', 'raise Other("old")',
                     'with handler: raise Broken("old")',
                     'try: raise Broken("old")\n    except Broken: pass']:
            with self.subTest(line=line):
                before, after = self.tree(line), self.tree(line.replace("old", "new"))
                self.assertFalse(observer["preserves_steps"](before, after))


class ScenarioSetup(unittest.TestCase):
    prepare = 'world.put(path, data)'
    verify = 'goes("check", world.run())'

    def kept(self, *steps):
        original = callback(self.prepare, self.verify)
        return observer["preserves_steps"](original, callback(*steps))

    def test_stronger_outcomes_retain_each_original_check(self):
        def keeps(old, new):
            return observer["preserves_steps"](callback(old), callback(new))
        check = 'if "next" not in said'
        stop = ': raise Broken("missing")'
        self.assertTrue(keeps(check + stop, check + ' or "task" not in said' + stop))
        self.assertTrue(keeps("assert code == 0", "assert code == 0 and ready"))
        self.assertFalse(keeps("assert 0 not in items", "assert 1 in items and 0 not in items"))
        self.assertFalse(keeps("assert code == 0", "assert code == 1"))
        self.assertFalse(keeps("assert code == 0", "assert code == 0 or ready"))
        for extra in (' and missing', ' or reset()', ' or (said := None)'):
            self.assertFalse(keeps(check + stop, check + extra + stop))
        self.assertFalse(keeps(check + stop, check + ' or missing: pass'))
        self.assertFalse(keeps(check + ' or missing' + stop, check + stop))

    def test_extra_check_cannot_consume_the_next_input(self):
        later = "assert 0 not in items"
        kept = observer["preserves_steps"]
        self.assertFalse(kept(callback("assert ready", later),
                              callback("assert ready and 1 in items", later)))
        step = "code, output = world.step(script)"
        overwrite = "assert (output := items)"
        self.assertFalse(kept(callback(step, overwrite, later),
                              callback(step, overwrite + " and 1 in output", later)))
        self.assertTrue(kept(callback(step, "assert ready", later),
                             callback(step, 'assert ready and "ok" in output', later)))
        self.assertFalse(kept(callback(step, "output = items", "assert ready", later),
                              callback(step, "output = items", "assert ready and 1 in output", later)))

    def test_only_checks_after_the_failure_can_be_extended(self):
        same = observer["same_failure_path"]
        original = callback("assert ready", "assert valid")
        stronger = callback("assert ready", "assert valid and complete")
        self.assertTrue(same(original, stronger, 2))
        self.assertFalse(same(original, stronger, 3))
        self.assertFalse(same(original, callback("assert ready and ok", "assert valid"), 3))
        self.assertFalse(same(original, callback("assert ready", "assert valid or complete"), 2))

    def test_setup_must_precede_operation(self):
        for steps in ((self.verify,), (self.verify, self.prepare),
                      ("if enabled: " + self.prepare, self.verify),
                      (self.prepare, "return", self.verify)):
            with self.subTest(steps=steps):
                self.assertFalse(self.kept(*steps))

    def test_loop_inputs_cannot_be_trimmed_after_setup(self):
        setup = "cases = list(inputs)"
        loop = "for case in cases: assert valid(case)"
        self.assertFalse(observer["preserves_steps"](callback(setup, loop),
                                                     callback(setup, "cases.pop()", loop)))

    def test_more_checks_preserve_setup(self):
        self.assertTrue(self.kept(self.prepare, "assert path", self.verify))


class SynchronousSteps(unittest.TestCase):
    def test_deferred_steps_cannot_keep_a_synchronous_verdict(self):
        before = ast.parse("def check(world):\n    assert world.ok").body[0]
        for extra in ("yield None", "yield from ()", "if False: yield 1"):
            with self.subTest(extra=extra):
                after = ast.parse("def check(world):\n    assert world.ok\n    " + extra).body[0]
                self.assertFalse(observer["preserves_steps"](before, after))
        async_def = ast.parse("async def check(world):\n    assert world.ok").body[0]
        self.assertFalse(observer["preserves_steps"](before, async_def))
        nested = ast.parse("def check(world):\n    def items(): yield 1\n    assert world.ok").body[0]
        self.assertTrue(observer["preserves_steps"](before, nested))

    def test_helper_cannot_return_unfinished_work(self):
        import subprocess
        import sys
        import tempfile

        program = """from types import SimpleNamespace
class Broken(Exception): pass
def is_at_the_end(world, work):
    if world.level == "merge":
        is_whole(world, work)
    elif world.files("HEAD") != work:
        raise Broken("what landed is not the work")
    yield None
def example(world):
    is_at_the_end(world, "wrong")
def halved(): pass
WAYS = {"example": example}
def main():
    WAYS["example"](SimpleNamespace(level="push", files=lambda _: "actual"))
main()
"""
        with tempfile.TemporaryDirectory() as tmp:
            candidate = Path(tmp, "candidate.py")
            receipt = Path(tmp, "receipt")
            for outcome, message in (("yield None", "deferred"), ("yield from ()", "deferred"),
                                     ("return iter(())", "deferred"), ("pass", "not the work")):
                with self.subTest(outcome=outcome):
                    text = program.replace("yield None", outcome)
                    if outcome.startswith("return"):
                        text = text.replace('"wrong"', '"actual"')
                    candidate.write_text(text)
                    result = subprocess.run([sys.executable, "-B", str(Path(__file__).with_name(
                        "observe_checks.py")), str(receipt), str(candidate)], text=True,
                        capture_output=True, timeout=10)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertIn(message, result.stderr)


if __name__ == "__main__":
    unittest.main()
