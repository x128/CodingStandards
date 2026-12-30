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
import io
from unittest.mock import patch

runner = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                            "templates/review/lib/selftest_groups.py"))


class Schedule(unittest.TestCase):
    def test_stdout_absent_at_startup(self):
        with patch("sys.stdout", None), patch("sys.stderr", io.StringIO()) as output:
            runner["announce"]("missing stdout")
        self.assertIn("missing stdout", output.getvalue())

    def test_closed_diagnostic_stream_preserves_error_on_stdout(self):
        closed = io.StringIO()
        closed.close()
        with patch("sys.stderr", closed), patch("sys.stdout", io.StringIO()) as output:
            runner["announce"]("failed probe", diagnostic=True)
        self.assertIn("failed probe", output.getvalue())

    def setUp(self):
        target = patch.dict("os.environ", SELFTEST_PASS="fixture", SELFTEST_COPY="")
        target.start()
        self.addCleanup(target.stop)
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

    def test_retry_priority_survives_other_versions_and_environments(self):
        jobs = {"long": "", "task": ""}
        (self.cache / "long.seconds").write_text("90")
        (self.cache / "task.seconds").write_text("1")
        calls = self.cache / "calls"

        def fixture(state):
            def prepare(group, root):
                if state == "broken":
                    raise ValueError("invalid input")
                root.mkdir()
                (root / "run-group").write_text(
                    f"echo ran >> '{calls}'\n" +
                    ("exit 1" if state == "failed" else "echo passed > finished"))
                return "launcher"

            return prepare

        def execute(version, environment, state):
            with patch.dict("os.environ", SELFTEST_PASS=str(self.cache / version)), \
                    tempfile.TemporaryDirectory() as work, patch.dict(
                        runner["run"].__globals__, prepare=fixture(state)):
                return runner["run"]("task", Path(work), self.cache, environment, self.acquire)

        def first(version, environment="env", state="ok"):
            with patch.dict("os.environ", SELFTEST_PASS=str(self.cache / version)), \
                    patch.dict(runner["run"].__globals__, prepare=fixture(state)):
                return runner["schedule"](jobs, self.cache, environment=environment)[0]

        self.assertFalse(execute("a", "env", "failed"))
        self.assertEqual(first("a", state="failed"), "task")
        self.assertEqual(first("b"), "long")
        self.assertEqual(first("a", "other", state="failed"), "long")
        self.assertTrue(execute("b", "env", "ok"))
        self.assertTrue(execute("a", "other", "ok"))
        self.assertEqual(first("a", state="failed"), "task")
        self.assertEqual(first("b"), "long")
        self.assertEqual(first("a", "other"), "long")
        with self.assertRaises(ValueError):
            execute("c", "env", "broken")
        self.assertTrue(execute("b", "env", "ok"))
        self.assertEqual(first("c"), "task")
        self.assertTrue(execute("c", "env", "ok"))
        self.assertEqual(first("c"), "long")
        self.assertTrue(execute("a", "env", "ok"))
        self.assertEqual(first("a", state="failed"), "task")
        self.assertEqual(first("a"), "long")
        self.assertEqual(calls.read_text().splitlines(), ["ran"] * 3)

    def test_retry_keys_without_a_target_and_with_matching_filenames(self):
        def prefix(target):
            with patch.dict("os.environ", SELFTEST_PASS=target):
                return runner["retry_prefix"]("env")

        self.assertNotEqual(prefix("a/pass"), prefix("b/pass"))
        with patch.dict(runner["retry_prefix"].__globals__, ROOT=self.cache,
                        INPUT_ROOTS=("source", "absent")):
            source = self.cache / "source"
            source.write_text("before")
            before = prefix("")
            source.write_text("after")
            self.assertNotEqual(before, prefix(""))
            source.write_text("before")
            self.assertEqual(before, prefix(""))

    def test_busy_retry_keeps_the_prepared_identity(self):
        record = self.cache / "task-key"
        pending = self.cache / "task.key.pending"
        pending.touch()
        def release(_):
            record.write_text("key")
            fcntl.flock(lock, fcntl.LOCK_UN)
            return False

        with record.with_suffix(".lock").open("a") as lock, patch.dict(
                runner["run"].__globals__, prepare=lambda *_: "", fingerprint=lambda *_: "key",
                retry_prefix=lambda _: next(prefixes)), patch.object(
                    runner["STOP"], "wait", side_effect=release):
            prefixes = iter(["original."])
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertTrue(runner["run"]("task", self.cache, self.cache, "env", self.acquire))
        self.assertFalse(pending.exists())

    def test_only_repeat_candidates_are_prepared_before_dispatch(self):
        jobs = {"long": "", "retry": "", "broken": ""}
        calls = []
        def prepare(group, root):
            calls.append(group)
            if group == "broken":
                raise ValueError("unavailable")
            root.mkdir()
            (root / "run-group").write_text("echo passed > finished")
            return "launcher"

        for group in ("retry", "broken"):
            (self.cache / f"{group}.sample.pending").touch()
        (self.cache / "long.seconds").write_text("90")
        prepared = {}
        with tempfile.TemporaryDirectory() as work, patch.dict(
                runner["run"].__globals__, prepare=prepare, fingerprint=lambda *_: "sample"):
            parent = Path(work)
            order = runner["schedule"](jobs, self.cache, "", "env", parent, prepared)
            self.assertCountEqual(calls, ["retry", "broken"])
            self.assertEqual(order[-1], "long")
            self.assertFalse(runner["run_groups"](
                order, 1, parent, self.cache, "env", self.acquire, prepared))
        self.assertCountEqual(calls, jobs.keys())
        self.assertFalse((self.cache / "retry.sample.pending").exists())
        self.assertTrue((self.cache / "broken.sample.pending").exists())
        self.assertTrue((self.cache / "long-sample").is_file())

    def test_supplement_retries_only_its_own_environment(self):
        import stack
        from types import SimpleNamespace
        jobs = {"long": "a", "retry": "b"}
        observed = []
        groups = SimpleNamespace(
            pieces=lambda: ("", {}), sections=lambda _: jobs,
            schedule=runner["schedule"], retry_prefix=runner["retry_prefix"],
            selftest_context=SimpleNamespace(),
            run_groups=lambda order, *args: observed.append(list(order)) is None)
        (self.cache / "long.seconds").write_text("20")
        (self.cache / "retry.seconds").write_text("1")
        (self.cache / (runner["retry_prefix"]("current") + "retry.unprepared")).touch()
        for env in ("current", "other"):
            stack.supplement(groups, self.cache, list(jobs), self.cache, env)
        self.assertEqual(observed, [["retry", "long"], ["long", "retry"]])

    def test_schedule(self):
        jobs = {"short": "a", "new": "bb", "long": "ccc", "retry": "d"}
        def order():
            return list(runner["schedule"](jobs, self.cache))

        self.assertEqual(order(), list(jobs))
        tiny = {"text": "# notes" * 100, "calls": "run a\nrun b\n"}
        self.assertEqual(runner["schedule"](tiny, self.cache, "run() { :; }"), ["calls", "text"])
        for name, duration in (("short", 80), ("long", 2), ("removed", 900), ("retry", 1)):
            runner["remember_time"](self.cache, name, duration)
        (self.cache / (runner["retry_prefix"]("") + "retry.unprepared")).touch()
        for bad in (b"NaN", b"inf", b"-1", b"0", b"", b"invalid", b"\xff"):
            (self.cache / "new.seconds").write_bytes(bad)
            self.assertEqual(order(), ["retry", "short", "new", "long"])
        (self.cache / (runner["retry_prefix"]("") + "new.unprepared")).touch()
        self.assertEqual(order(), ["retry", "new", "short", "long"])
        for name in ("long", "retry"):
            (self.cache / (name + ".seconds")).unlink()
        (self.cache / (runner["retry_prefix"]("") + "retry.unprepared")).unlink()
        (self.cache / (runner["retry_prefix"]("") + "new.unprepared")).unlink()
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
        (self.cache / (runner["retry_prefix"]("") + "1.unprepared")).touch()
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
        self.assertEqual(len(list(self.cache.glob("task.*.pending"))), 1)
        self.assertFalse((self.cache / "task.seconds").exists())

    def test_group_failure_names_the_exception_and_keeps_other_results(self):
        messages = []
        def attempt(group, *args):
            if group == "bad":
                raise PermissionError("cannot read")
            messages.append(group)
            return True

        with patch.dict(runner["run_groups"].__globals__, attempt=attempt,
                        announce=lambda line, **kwargs: messages.append(line)):
            self.assertFalse(runner["run_groups"](["bad", "good"], 1, self.cache,
                                                  self.cache, "env", self.acquire))
        self.assertEqual(messages, ["FAIL  bad: PermissionError: cannot read", "good"])

    def test_closed_progress_stream_does_not_skip_the_next_group(self):
        seen = []
        def attempt(group, *args):
            seen.append(group)
            if group == "first":
                raise OSError("group failed")
            return True

        with patch.dict(runner["run_groups"].__globals__, attempt=attempt), \
                patch("builtins.print", side_effect=BrokenPipeError("closed")):
            self.assertFalse(runner["run_groups"](["first", "second"], 1, self.cache,
                                                  self.cache, "env", self.acquire))
        self.assertEqual(seen, ["first", "second"])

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
        def pending():
            return set(self.cache.glob("task.*.pending"))
        self.assertFalse(execute("exit 0"))
        first = pending()
        self.assertEqual(len(first), 1)
        self.assertFalse(timing.exists())
        self.assertTrue(execute("echo passed > finished"))
        self.assertEqual(pending(), first)
        self.assertGreater(float(timing.read_text()), 0)
        timing.write_text("100")
        self.assertTrue(execute("echo passed > finished"))
        self.assertEqual(timing.read_text(), "100")
        unlink = Path.unlink
        def unavailable(path, **kwargs):
            if path.suffix == ".pending":
                raise OSError("history read-only")
            return unlink(path, **kwargs)
        with patch.object(Path, "unlink", unavailable):
            self.assertTrue(execute("echo passed > finished"))
        self.assertFalse(execute("exit 1"))
        self.assertEqual(len(pending()), 2)
        self.assertEqual(timing.read_text(), "100")


if __name__ == "__main__":
    unittest.main()
