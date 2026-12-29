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


class ScenarioSetup(unittest.TestCase):
    prepare = 'world.put(path, data)'
    verify = 'goes("check", world.run())'

    def kept(self, *steps):
        original = callback(self.prepare, self.verify)
        return observer["preserves_steps"](original, callback(*steps))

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
