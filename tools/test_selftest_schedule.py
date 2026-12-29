"""Exercise selection and real group processes in a disposable self-test cache."""
from contextlib import nullcontext
from pathlib import Path
from itertools import product
import heapq
import random
import runpy
import statistics
import subprocess
import fcntl
import tempfile
import threading
import unittest
from unittest.mock import patch

runner = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                            "templates/review/lib/selftest_groups.py"))


class Schedule(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.acquire = lambda _: nullcontext(True)

    def test_only_a_complete_schedule_can_publish_a_pass(self):
        def exercise(order, success=True):
            target = self.cache / "receipt"
            target.unlink(missing_ok=True)
            jobs = {"one": "a", "two": "b"}
            def plan(items, *_):
                items.pop("two")  # The scheduler must not redefine the expected set.
                return order

            with patch.dict(runner["main"].__globals__, ROOT=self.cache, schedule=plan,
                            pieces=lambda: ("", {"fixtures": ""}), sections=lambda _: jobs), \
                    patch.dict("os.environ", SELFTEST_COPY=str(self.cache),
                               SELFTEST_PASS=str(target)), patch("sys.argv", ["test", str(self.cache)]), \
                    patch("signal.signal"), patch.object(runner["selftest_context"], "contexts",
                                                         return_value=("receipt-env", "worker-env")), \
                    patch.object(runpy, "run_path", return_value={"capacity": lambda: 1,
                                                                  "worker": self.acquire}), \
                    patch.dict(runner["main"].__globals__, attempt=lambda *args: success):
                result = runner["main"]()
            self.assertEqual(target.exists(), result == 0)
            return result

        for order in ([], ["one"], ["one", "one"], ["one", "two", "one"], ["one", "other"]):
            with self.subTest(order=order):
                self.assertNotEqual(exercise(order), 0)
        for order in (["one", "two"], ["two", "one"]):
            self.assertEqual(exercise(order), 0)
            self.assertNotEqual(exercise(order, False), 0)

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
        for name in ("long", "retry"):
            (self.cache / (name + ".seconds")).unlink()
        (self.cache / "retry.pending").unlink()
        (self.cache / "new.pending").unlink()
        jobs["short"] = jobs.pop("short")
        self.assertEqual(order()[0], "short")

    def test_replay_measured_groups_without_rescanning_sources(self):
        # Synthetic costs in arbitrary units. The longest source is cheapest.
        jobs = {str(n): "x" * (10 - n) for n in range(1, 10)}
        costs = {name: int(name) ** 2 for name in jobs}
        for name, cost in costs.items():
            runner["remember_time"](self.cache, name, cost)

        def finish(order):
            self.assertCountEqual(order, jobs)
            slots = [0] * 3
            for name in order:
                heapq.heapreplace(slots, slots[0] + costs[name])
            return max(slots)

        by_length = sorted(jobs, key=lambda n: -len(jobs[n]))
        shuffled = [finish(random.Random(seed).sample(list(jobs), len(jobs)))
                    for seed in range(31)]
        # No source text is needed when every group has an observation.
        measured = runner["schedule"](dict.fromkeys(jobs), self.cache)
        self.assertLess(finish(measured), finish(by_length))
        self.assertLess(finish(measured), statistics.median(shuffled))
        (self.cache / "1.pending").touch()
        self.assertEqual(runner["schedule"](jobs, self.cache)[0], "1")

    def test_equal_observations_keep_the_declared_order(self):
        for name in ("simple", "many"):
            runner["remember_time"](self.cache, name, 5)
        jobs = {"simple": "true", "many": "run a\nrun b\n"}
        self.assertEqual(runner["schedule"](jobs, self.cache, "run() { :; }"), list(jobs))

    def test_contended_groups_leave_workers_available(self):
        def prepare(group, root):
            root.mkdir()
            (root / "run-group").write_text("echo passed > finished")
            return "launcher"

        with tempfile.TemporaryDirectory() as work, patch.dict(
                runner["run"].__globals__, {"prepare": prepare, "fingerprint": lambda *_: "key"}):
            lock = (self.cache / "busy-key.lock").open("a")
            self.addCleanup(lock.close)
            fcntl.flock(lock, fcntl.LOCK_EX)
            original = runner["attempt"]
            attempts = []
            def execute(group, *args):
                attempts.append(group)
                if group == "free" or len(attempts) >= 3:
                    (self.cache / "busy-key").write_text("key")
                    lock.close()
                return original(group, *args)

            with patch.dict(runner["run_groups"].__globals__, {"attempt": execute}):
                self.assertTrue(runner["run_groups"](["busy", "free", "later"], 1, Path(work), self.cache, "", self.acquire))
            self.assertEqual(attempts, ["busy", "free", "busy", "later"])
            self.assertFalse((Path(work) / "busy-work").exists())

    def test_another_worker_can_retry_while_the_first_is_busy(self):
        short = threading.Event()
        slow = threading.Event()
        retried = threading.Event()
        attempts = []

        def execute(group, parent, cache, environment, key, acquire):
            attempts.append(group)
            if group == "retry":
                if key is None:
                    return "key" if short.wait(3) else False
                retried.set()
                return True
            if group == "slow":
                slow.set()
                return retried.wait(3)
            if group == "short":
                short.set()
                return slow.wait(3)
            return retried.is_set()

        with patch.dict(runner["run_groups"].__globals__, {"attempt": execute}):
            self.assertTrue(runner["run_groups"](
                ["retry", "short", "slow", "last"], 2, self.cache, self.cache, "", self.acquire))
        self.assertEqual(attempts.count("retry"), 2)

    def test_prepare_failure_leaves_other_work_runnable(self):
        jobs = {"ready": "run", "broken": "run"}
        attempted = []
        def prepare(group, root):
            attempted.append(group)
            if attempted == ["broken"]:
                raise OSError("missing input")
            return "launcher"

        for name in jobs:
            (self.cache / (name + "-key")).write_text("key")
        with patch.dict(runner["run_groups"].__globals__, {
                "prepare": prepare, "fingerprint": lambda *_: "key"}):
            self.assertFalse(runner["run_groups"](
                ["broken", "ready"], 1, self.cache, self.cache, "", self.fail))
            self.assertEqual(attempted, ["broken", "ready"])
            self.assertEqual(runner["schedule"](jobs, self.cache), ["broken", "ready"])
            self.assertTrue(runner["run"]("broken", self.cache, self.cache, "", self.fail))
            self.assertEqual(runner["schedule"](jobs, self.cache), ["ready", "broken"])

    def test_direct_call_never_returns_a_busy_key_as_success(self):
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt), tempfile.TemporaryDirectory() as work:
                name = "stop" if interrupt else "retry"
                record = self.cache / (name + "-key")
                with record.with_suffix(".lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    def waiting(_):
                        if not interrupt:
                            record.write_text("key")
                            fcntl.flock(lock, fcntl.LOCK_UN)
                        return interrupt

                    with patch.dict(runner["run"].__globals__, {
                            "prepare": lambda *_: "launcher", "fingerprint": lambda *_: "key"}), \
                            patch.object(runner["STOP"], "wait", side_effect=waiting) as wait:
                        result = runner["run"](name, Path(work), self.cache, "env", self.acquire)
                    self.assertIs(result, not interrupt)
                    wait.assert_called_once()
                    self.assertEqual(record.exists(), not interrupt)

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
            self.assertFalse(runner["run"]("task", Path(work), self.cache, "env", self.acquire))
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
                return runner["run"]("task", Path(work), self.cache, "env", self.acquire)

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
