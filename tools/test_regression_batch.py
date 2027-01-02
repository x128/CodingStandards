"""One regression per landed stack, including interrupted publication."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
import fcntl
import os
import tempfile
import threading
import unittest
from unittest.mock import patch

import regression
import stack


class Batch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.common = Path(tmp.name)
        store = self.common / "regression"
        store.mkdir()
        self.pending = store / "pending.json"
        config = patch.multiple(regression, common=self.common, store=store,
                                pending=self.pending, create=True)
        config.start()
        self.addCleanup(config.stop)

    def publish(self, finish):
        ready = threading.Event()
        lock = fcntl.flock

        def observe(handle, mode):
            if mode == fcntl.LOCK_SH and Path(handle.name).name.startswith("landing-"):
                with self.assertRaises(BlockingIOError):
                    lock(handle, mode | fcntl.LOCK_NB)
                ready.set()
            lock(handle, mode)

        regression.save(self.pending, ["first", 1])
        with ThreadPoolExecutor(1) as pool, patch.object(regression, "run") as run, \
                patch.object(regression.os, "nice"), patch.object(regression.time, "sleep"), \
                patch.object(fcntl, "flock", side_effect=observe):
            try:
                with stack.landing(self.common):
                    first = pool.submit(regression.worker, 1)
                    self.assertTrue(ready.wait(2))
                    self.assertFalse(run.called or first.done())
                    if not finish:
                        raise InterruptedError
                    regression.save(self.pending, ["second", 2])
            except InterruptedError:
                pass
            first.result(timeout=2)
            if finish:
                regression.worker(2)
            run.assert_called_once_with("second" if finish else "first")

    def test_dispatch_holds_one_batch_for_pairs_and_longer_stacks(self):
        def dispatch(base, args):
            self.assertEqual(base, "base")
            batch = self.common / os.environ["STANDARDS_LANDING"]
            with batch.open("rb") as handle, self.assertRaises(BlockingIOError):
                fcntl.flock(handle, fcntl.LOCK_SH | fcntl.LOCK_NB)
            return batch

        with patch.object(stack, "rev", return_value="base"), \
                patch.object(stack, "output", return_value=str(self.common)), \
                patch.object(stack, "long_stack", side_effect=dispatch), \
                patch.dict(os.environ, STANDARDS_LANDING="outer"):
            for count in (2, 3, 9):
                with self.subTest(count=count):
                    batch = stack.main("--stack", *(["1", "head", "2", "result"] * count))
                    self.assertFalse(batch.exists())
                    self.assertEqual(os.environ["STANDARDS_LANDING"], "outer")

    def test_stack_finished_during_the_quiet_period(self):
        with stack.landing(self.common):
            batch = os.environ["STANDARDS_LANDING"]
        self.assertFalse((self.common / batch).exists())
        regression.save(self.pending, ["latest", 2])
        with patch.dict(os.environ, STANDARDS_LANDING=batch), patch.object(regression, "run") as run, \
                patch.object(regression.os, "nice"), patch.object(regression.time, "sleep"):
            regression.worker(1)
            regression.worker(2)
            run.assert_called_once_with("latest")

    def test_recover_closed_issue_without_closing_it_twice(self):
        with patch.object(stack, "output", side_effect=["tracker", "CLOSED"]), \
                patch.object(stack, "checkout", return_value=nullcontext(self.common)), \
                patch.object(stack.subprocess, "run") as call:
            stack.close_late("merged", "tracker", "1", "result")
        self.assertEqual(call.call_count, 1)
        self.assertEqual(call.call_args.args[0][-2:], ["queue", "merged"])

    def test_slow_second_merge(self):
        self.publish(True)

    def test_interrupted_after_first_merge(self):
        self.publish(False)


if __name__ == "__main__":
    unittest.main()
