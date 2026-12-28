"""Fault checks report as completed, but the final list stays reproducible."""
import importlib.util
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("ways", Path(__file__).with_name("whole-way.py"))
ways = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ways)


class Progress(unittest.TestCase):
    def setUp(self):
        workers = {"capacity": lambda: 2, "worker": tempfile.TemporaryFile, "inherited": lambda: False}
        mock = patch.object(ways, "check_workers", return_value=workers)
        mock.start()
        self.addCleanup(mock.stop)

    def probes(self, names):
        faults = {name: (name, "script", "right", "wrong") for name in names}
        return ways.prove("fixture", faults, clean_ways=names)

    def exercise(self, names, fast_failure=False, broken=False):
        reported = threading.Event()
        output = []
        calls = []
        folders = []

        def copy(standards, folder, fault):
            folders.append(Path(folder))
            return "copy"

        def run(args, *unused):
            name = args[args.index("--only") + 1]
            calls.append(name)
            if broken:
                raise FileNotFoundError(2, "no process", "missing-tool")
            if name == "slow":
                self.assertTrue(reported.wait(3), "fast result still hidden")
            if name == "slow" or fast_failure:
                return 1
            return 0

        def report(line, *, flush):
            self.assertTrue(flush)
            output.append(line)
            if "fast" in line:
                reported.set()

        with patch.object(ways, "broken", copy), patch.object(ways, "run_candidate", run), \
                patch("builtins.print", report):
            try:
                missed = self.probes(names)
            finally:
                self.assertFalse(any(folder.exists() for folder in folders))
        self.assertCountEqual(calls, names)
        self.assertEqual(len(output), len(names))
        return missed, output

    def test_fast_miss_visible_before_slow_miss(self):
        missed, output = self.exercise(["slow", "fast"], fast_failure=True)
        self.assertEqual(missed, ["slow", "fast"])
        for name, line in zip(["fast", "slow"], output):
            self.assertIn("FAIL  seen when put back: " + name, line)
            self.assertIn("not seen on: " + name, line)

    def test_fast_success_visible_before_slow_miss(self):
        missed, output = self.exercise(["slow", "fast"])
        self.assertEqual(missed, ["slow"])
        self.assertEqual(output[0], "ok    seen when put back: fast")

    def test_exception_does_not_hide_sibling_results(self):
        announced = threading.Event()
        output = []

        def run(args, *unused):
            if "fast" in args:
                raise FileNotFoundError(2, "no process", "missing-tool")
            self.assertTrue(announced.wait(3))
            return 1

        def report(line, *, flush):
            self.assertTrue(flush)
            output.append(line)
            if "fast" in line:
                announced.set()

        with patch.object(ways, "broken", return_value="copy"), \
                patch.object(ways, "run_candidate", run), patch("builtins.print", report):
            with self.assertRaisesRegex(OSError, "no process"):
                self.probes(["slow", "fast"])
        self.assertEqual(len(output), 2)
        self.assertIn("fast", output[0])
        self.assertIn("missing-tool", output[0])
        self.assertIn("FileNotFoundError", output[0])
        self.assertIn("not seen on: slow", output[1])

    def test_multiple_exceptions_propagate_in_original_order(self):
        second = threading.Event()
        output = []

        def run(args, *unused):
            if "slow" in args:
                self.assertTrue(second.wait(3))
                raise ValueError("first fault")
            raise OSError("second fault")

        def report(line, **kwargs):
            output.append(line)
            second.set()

        with patch.object(ways, "broken", return_value="copy"), \
                patch.object(ways, "run_candidate", run), patch("builtins.print", report):
            with self.assertRaisesRegex(ValueError, "first fault"):
                self.probes(["slow", "fast"])
        self.assertEqual(len(output), 2)
        self.assertIn("OSError", output[0])
        self.assertIn("second fault", output[0])
        self.assertIn("ValueError", output[1])

    def test_ordinary_failure_does_not_hide_later_results(self):
        announced = threading.Event()
        output, calls, folders = [], [], []
        error = OSError("cannot read fixture")

        def run(standards, folder, name):
            folders.append(Path(folder))
            calls.append(name)
            if name == "early":
                raise error
            self.assertTrue(announced.wait(3))
            return [(name, "failed", ["private output"])] if name == "late" else []

        def report(line, *, flush):
            self.assertTrue(flush)
            output.append(line)
            if "early" in line:
                announced.set()

        with patch.object(ways, "World"), patch.object(ways, "every_file"), \
                patch.object(ways, "halved", return_value=[]), patch.object(ways, "try_way", run), \
                patch.object(ways, "WAYS", dict.fromkeys(["early", "late", "ok"])), \
                patch("builtins.print", report):
            with self.assertRaises(OSError) as caught:
                with patch.object(sys, "argv", ["unrelated", "--full"]):
                    ways.try_all("fixture")
        self.assertIs(caught.exception, error)
        self.assertCountEqual(calls, ["early", "late", "ok"])
        self.assertFalse(any(folder.exists() for folder in folders))
        self.assertCountEqual(output, ["ok    files", "FAIL  late", "ok    ok", "\nlate\n  failed",
                                        "FAIL  check raised OSError: early — cannot read fixture"])

    def test_ordinary_errors_after_success_and_failure(self):
        reported = threading.Event()
        output, calls, folders = [], [], []
        first, second = ValueError("first"), subprocess.CalledProcessError(returncode=17, cmd="synthetic")

        def run(standards, folder, name):
            folders.append(Path(folder))
            calls.append(name)
            if name in ("error1", "error2"):
                self.assertTrue(reported.wait(3))
                raise first if name == "error1" else second
            if name == "missed":
                return [(name, "failed", ["first log", "second log"])]
            return [(name, "other", ["third log"])] if name == "another" else []

        def report(line, *, flush):
            self.assertTrue(flush)
            output.append(line)
            if {"ok    ready", "FAIL  missed", "FAIL  another"}.issubset(output):
                reported.set()

        names = ["ready", "missed", "another", "error1", "error2"]
        with patch.object(ways, "World"), patch.object(ways, "every_file"), \
                patch.object(ways, "halved", return_value=[]), patch.object(ways, "try_way", run), \
                patch.object(ways, "WAYS", dict.fromkeys(names)), patch("builtins.print", report):
            with self.assertRaises(ValueError) as caught:
                with patch.object(sys, "argv", ["checker", "--ful"]):
                    ways.main()
        self.assertIs(caught.exception, first)
        self.assertCountEqual(calls, names)
        self.assertFalse(any(folder.exists() for folder in folders))
        self.assertCountEqual(output, ["ok    files", "ok    ready", "FAIL  missed",
                                       "\nmissed\n  failed", "    first log\n    second log",
                                       "FAIL  another", "\nanother\n  other", "    third log",
                                       "FAIL  check raised ValueError: error1 — first",
                                       f"FAIL  check raised CalledProcessError: error2 — {second}"])

    def test_gate_keeps_details_when_later_phase_raises(self):
        for flags in ([], ["--full"]):
            error = RuntimeError("later phase")
            output = []
            with patch.object(ways, "cases_of", return_value=set()), \
                    patch.object(ways, "asks_of_user", return_value=0), \
                    patch.object(ways, "load"), patch.object(ways, "try_all", return_value=[
                        ("ordinary", "reason", ["trace line"])]), \
                    patch.object(ways.os.path, "isfile", side_effect=error), \
                    patch.object(sys, "argv", ["checker", "--gate", "fixture", *flags]), \
                    patch("builtins.print", side_effect=lambda line, **kw: output.append(line)):
                with self.assertRaises(RuntimeError) as caught:
                    ways.main()
            self.assertIs(caught.exception, error)
            self.assertEqual(output.count("\nordinary\n  reason"), 1)
            self.assertEqual(output.count("    trace line"), int(bool(flags)))
            self.assertFalse(ways.full_report.get())

    def test_selected_success(self):
        for flags in ([], ["--full"]):
            with patch.object(ways, "WAYS", {"included": None, "excluded": None}), \
                    patch.object(ways, "try_way", return_value=[]) as run, \
                    patch.object(sys, "argv", ["checker", *flags]), patch("builtins.print") as report:
                self.assertEqual(ways.try_all("fixture", only=["included"]), [])
            run.assert_called_once()
            self.assertEqual(run.call_args.args[-1], "included")
            report.assert_called_once_with("ok    included", flush=True)

    def test_no_matching_ordinary_scenarios(self):
        with patch.object(ways, "WAYS", {}), patch.object(ways, "try_way") as run, \
                patch("builtins.print") as report:
            self.assertEqual(ways.try_all("fixture", only="absent"), [])
            run.assert_not_called()
            report.assert_not_called()

    def test_retry_reuses_only_successes_and_reports_each_failed_attempt(self):
        calls, output = [], []
        error = RuntimeError("interrupted")
        def run(standards, folder, name):
            calls.append(name)
            if name == "broken":
                raise error
            if name == "failed":
                return [(name, f"reason {calls.count(name)}", ["log"])]
            return []
        workers = {"capacity": lambda: 1, "worker": tempfile.TemporaryFile, "inherited": lambda: False}
        names = ["ok", "broken", "failed"]
        with tempfile.TemporaryDirectory() as history, tempfile.TemporaryDirectory() as progress, \
                patch.object(ways, "check_workers", return_value=workers), \
                patch.object(ways, "WAYS", dict.fromkeys(names)), patch.object(ways, "try_way", run), \
                patch("builtins.print", side_effect=lambda line, **kw: output.append(line)):
            for attempt in (1, 2):
                with self.assertRaises(RuntimeError) as caught:
                    ways.try_all("fixture", names, progress=progress, history=history)
                self.assertIs(caught.exception, error)
                self.assertTrue(ways.retry_hint(history, "base checker", "broken"))
                self.assertTrue(ways.retry_hint(history, "base checker", "failed"))
                self.assertEqual(output.count(f"\nfailed\n  reason {attempt}"), 1)
        self.assertEqual(calls, names + ["broken", "failed"])
        self.assertEqual(output.count("Resuming: base checker already passed: ok"), 1)

    def test_retry_order_does_not_change_which_error_propagates(self):
        calls = []
        def run(name):
            calls.append(name)
            if name != "ok":
                raise ValueError(name)
            return []

        with tempfile.TemporaryDirectory() as history, patch("builtins.print"), \
                ways.concurrent.futures.ThreadPoolExecutor(1) as pool:
            ways.retry_hint(history, "phase", "second", True)
            stream = ways.completed(pool, ["first", "second", "ok"], run, history, "phase")
            self.assertEqual(next(stream), ("ok", []))
            with self.assertRaisesRegex(ValueError, "first"):
                next(stream)
            self.assertEqual(calls, ["second", "first", "ok"])
            self.assertTrue(ways.retry_hint(history, "phase", "first"))
            self.assertTrue(ways.retry_hint(history, "phase", "second"))
            self.assertFalse(ways.retry_hint(history, "phase", "ok"))

    def test_retry_environment_only_changes_dispatch(self):
        calls = []
        def run(standards, folder, name):
            calls.append(name)
            raise ValueError(name)

        workers = {"capacity": lambda: 1, "worker": tempfile.TemporaryFile, "inherited": lambda: False}
        with patch.object(ways, "check_workers", return_value=workers), \
                patch.dict(ways.os.environ, STANDARDS_RETRY_FIRST="second"), \
                patch.object(ways, "WAYS", dict.fromkeys(["first", "second"])), \
                patch.object(ways, "try_way", run), patch("builtins.print"):
            with self.assertRaisesRegex(ValueError, "first"):
                ways.try_all("fixture", only=["first", "second"])
        self.assertEqual(calls, ["second", "first"])

    def test_empty(self):
        self.assertEqual(self.exercise([]), ([], []))

    def test_exceptions_propagate_after_cleanup(self):
        with self.assertRaisesRegex(OSError, "no process"):
            self.exercise(["broken"], broken=True)


if __name__ == "__main__":
    unittest.main()
