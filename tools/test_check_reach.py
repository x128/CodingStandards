"""Test the repeat plan without executing a project's builds or a full gate."""
import os
import threading
import runpy
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

CHECK = Path(__file__).with_name('whole-way.py').resolve()
ways = runpy.run_path(str(CHECK))
SOURCE = CHECK.read_text()


class Repeat(unittest.TestCase):
    def plan(self, old, new):
        with tempfile.TemporaryDirectory() as tmp:
            before, after = Path(tmp)/'old.py', Path(tmp)/'new.py'
            before.write_text(old)
            after.write_text(new)
            return ways['changed_ways'](str(before), str(after), ways['WAYS'])

    def test_isolated_function(self):
        new = SOURCE.replace('def failed_qa(world):', 'def failed_qa(world):\n    raise Broken("new")')
        self.assertEqual(self.plan(SOURCE, new), ['stops: failed /qa'])

    def test_shared_helper(self):
        new = SOURCE.replace('def to_merge(world):', 'def to_merge(world):\n    print(1)')
        expected = ["stops: another task's file", "stops: a red check", "stops: a red test",
                    "stops: not what was asked"]
        self.assertEqual(self.plan(SOURCE, new), expected)

    def test_indirect_call(self):
        new = SOURCE.replace('def command_spans(text):', 'def command_spans(text):\n    print(1)')
        self.assertEqual(self.plan(SOURCE, new), ['the texts name what is there'])

    def test_dynamic_lookup_forces_full_repeat(self):
        old = SOURCE.replace('def no_review(world):',
                             'def no_review(world):\n    globals()["to_merge"](world)')
        new = old.replace('def failed_qa(world):', 'def failed_qa(world):\n    print(1)')
        new = new.replace('def to_merge(world):', 'def to_merge(world):\n    raise Broken("changed")')
        self.assertIsNone(self.plan(old, new))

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
            with patch.dict(gate.__globals__, try_all=lambda *_: [], prove=lambda *_: []), \
                    patch('subprocess.run') as cmd:
                cmd.return_value.returncode = 1
                self.assertTrue(gate(str(root)))
                self.assertEqual(cmd.call_count, 1)
                self.assertEqual(cmd.call_args.args[0][-2:], ['--only', 'stops: failed /qa'])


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

    def test_probe_needs_open_slot(self):
        with self.pool["worker"]() as slot:
            with patch.dict(os.environ, STANDARDS_PROBE_FD=str(slot.fileno())):
                self.assertTrue(self.pool["inherited"]())
            with patch.dict(os.environ, STANDARDS_PROBE_FD="0"):
                self.assertFalse(self.pool["inherited"]())


if __name__ == '__main__':
    unittest.main()
