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
        for block in ("found.clear()", "discard(found)", "if selected(name): found.pop()"):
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


if __name__ == "__main__":
    unittest.main()
