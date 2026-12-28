"""Check which scripts a source assertion covers, without running a candidate."""
import ast
from pathlib import Path
import runpy
from textwrap import indent
import unittest

source_guards = runpy.run_path(str(Path(__file__).with_name("observe_checks.py")))["source_guards"]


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

    def test_existing_binding_changes_value(self):
        before = detection("for found in results: pass")
        self.assertTrue(before - detection("for found in [None]: pass"))

    def test_independent_loop_preserves_result(self):
        self.assertFalse(detection("") - detection("for other in results: assert other"))


if __name__ == "__main__":
    unittest.main()
