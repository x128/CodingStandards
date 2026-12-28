"""Check which scripts a source assertion covers, without running a candidate."""
import ast
from pathlib import Path
import runpy
import unittest

source_guards = runpy.run_path(str(Path(__file__).with_name("observe_checks.py")))["source_guards"]


def checks(body):
    return source_guards(ast.parse("def check(world):\n    for name in scripts:\n" + body).body[0])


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


if __name__ == "__main__":
    unittest.main()
