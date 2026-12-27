"""Exercise selection and real group processes in a disposable self-test cache."""
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import patch

runner = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                            "templates/review/lib/selftest_groups.py"))


class Schedule(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)

    def test_schedule(self):
        jobs = {"short": "a", "new": "bb", "long": "ccc", "retry": "d"}
        def order():
            return list(runner["schedule"](jobs, self.cache))

        self.assertEqual(order(), list(jobs))
        tiny = {"text": "# notes" * 100, "calls": "run a\nrun b\n"}
        self.assertEqual(runner["schedule"](tiny, self.cache, "run() { :; }"), ["calls", "text"])
        for name, duration in (("short", 80), ("long", 2), ("removed", 900), ("retry", 1)):
            runner["remember_time"](self.cache, name, duration)
        (self.cache / "retry.pending").touch()
        for bad in (b"NaN", b"inf", b"-1", b"0", b"", b"invalid", b"\xff"):
            (self.cache / "new.seconds").write_bytes(bad)
            self.assertEqual(order(), ["retry", "short", "new", "long"])
        (self.cache / "new.pending").touch()
        self.assertEqual(order(), ["retry", "new", "short", "long"])

    def test_interruption(self):
        def prepare(group, root):
            root.mkdir()
            (root / "run-group").write_text("sleep 10")
            return "launcher"

        stop = runner["STOP"]
        self.addCleanup(stop.clear)
        with tempfile.TemporaryDirectory() as work, patch.dict(
                runner["run"].__globals__, {"prepare": prepare}), patch.object(
                    stop, "wait", return_value=True):
            self.assertFalse(runner["run"]("task", Path(work), self.cache, "env"))
        self.assertTrue((self.cache / "task.pending").exists())
        self.assertFalse((self.cache / "task.seconds").exists())

    def test_pass_cache_and_failure(self):
        def execute(command):
            def prepare(group, root):
                root.mkdir()
                (root / "run-group").write_text(command)
                return "launcher"

            with tempfile.TemporaryDirectory() as work, patch.dict(
                    runner["run"].__globals__, {"prepare": prepare}):
                return runner["run"]("task", Path(work), self.cache, "env")

        timing = self.cache / "task.seconds"
        pending = self.cache / "task.pending"
        self.assertFalse(execute("exit 0"))
        self.assertTrue(pending.exists())
        self.assertFalse(timing.exists())
        self.assertTrue(execute("echo passed > finished"))
        self.assertFalse(pending.exists())
        self.assertGreater(float(timing.read_text()), 0)
        timing.write_text("100")
        self.assertTrue(execute("echo passed > finished"))
        self.assertEqual(timing.read_text(), "100")
        self.assertFalse(execute("exit 1"))
        self.assertTrue(pending.exists())
        self.assertEqual(timing.read_text(), "100")


if __name__ == "__main__":
    unittest.main()
