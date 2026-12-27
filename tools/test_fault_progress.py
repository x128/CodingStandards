"""Fault checks report as completed, but the final list stays reproducible."""
import importlib.util
from pathlib import Path
import subprocess
import threading
import unittest
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("ways", Path(__file__).with_name("whole-way.py"))
ways = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ways)


class Progress(unittest.TestCase):
    def exercise(self, names, fast_failure=False, broken=False):
        reported = threading.Event()
        output = []
        calls = []
        folders = []

        def copy(standards, folder, fault):
            folders.append(Path(folder))
            return "copy"

        def run(args, **kwargs):
            name = args[args.index("--only") + 1]
            calls.append(name)
            if broken:
                raise OSError("no process")
            if name == "slow":
                self.assertTrue(reported.wait(3), "fast result still hidden")
            if name == "slow" or fast_failure:
                return subprocess.CompletedProcess(args, 0, "", "details for " + name)
            return subprocess.CompletedProcess(args, 1, "FAIL  " + name + "\n", "")

        def report(line, *, flush):
            self.assertTrue(flush)
            output.append(line)
            if "fast" in line:
                reported.set()

        with patch.object(ways, "broken", copy), patch.object(ways.subprocess, "run", run), \
                patch("builtins.print", report), patch.object(ways.os, "cpu_count", return_value=2):
            try:
                missed = ways.prove("fixture", {name: [name] for name in names})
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
            self.assertIn("details for " + name, line)

    def test_fast_success_visible_before_slow_miss(self):
        missed, output = self.exercise(["slow", "fast"])
        self.assertEqual(missed, ["slow"])
        self.assertEqual(output[0], "ok    seen when put back: fast")

    def test_exception_does_not_hide_sibling_results(self):
        announced = threading.Event()
        output = []

        def run(args, **kwargs):
            if "fast" in args:
                raise OSError("no process")
            self.assertTrue(announced.wait(3))
            return subprocess.CompletedProcess(args, 0, "", "slow evidence")

        def report(line, *, flush):
            self.assertTrue(flush)
            output.append(line)
            if "fast" in line:
                announced.set()

        with patch.object(ways, "broken", return_value="copy"), \
                patch.object(ways.subprocess, "run", run), patch("builtins.print", report):
            with self.assertRaisesRegex(OSError, "no process"):
                ways.prove("fixture", {"slow": ["slow"], "fast": ["fast"]})
        self.assertEqual(len(output), 2)
        self.assertIn("fast", output[0])
        self.assertIn("slow evidence", output[1])

    def test_multiple_exceptions_propagate_in_original_order(self):
        second = threading.Event()
        output = []

        def run(args, **kwargs):
            if "slow" in args:
                self.assertTrue(second.wait(3))
                raise ValueError("first fault")
            raise OSError("second fault")

        def report(line, **kwargs):
            output.append(line)
            second.set()

        with patch.object(ways, "broken", return_value="copy"), \
                patch.object(ways.subprocess, "run", run), patch("builtins.print", report):
            with self.assertRaisesRegex(ValueError, "first fault"):
                ways.prove("fixture", {"slow": ["slow"], "fast": ["fast"]})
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
            return [(name, "failed", "")] if name == "late" else []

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
                ways.try_all("fixture")
        self.assertIs(caught.exception, error)
        self.assertCountEqual(calls, ["early", "late", "ok"])
        self.assertFalse(any(folder.exists() for folder in folders))
        self.assertCountEqual(output, ["ok    files", "FAIL  late", "ok    ok",
                                        "FAIL  check raised OSError: early — cannot read fixture"])

    def test_ordinary_errors_after_success_and_failure(self):
        reported = threading.Event()
        output, calls, folders = [], [], []
        first, second = ValueError("first"), OSError("second")

        def run(standards, folder, name):
            folders.append(Path(folder))
            calls.append(name)
            if name in ("error1", "error2"):
                self.assertTrue(reported.wait(3))
                raise first if name == "error1" else second
            return [(name, "failed", "")] if name == "missed" else []

        def report(line, *, flush):
            self.assertTrue(flush)
            output.append(line)
            if "ok    ready" in output and "FAIL  missed" in output:
                reported.set()

        names = ["ready", "missed", "error1", "error2"]
        with patch.object(ways, "World"), patch.object(ways, "every_file"), \
                patch.object(ways, "halved", return_value=[]), patch.object(ways, "try_way", run), \
                patch.object(ways, "WAYS", dict.fromkeys(names)), patch("builtins.print", report):
            with self.assertRaises(ValueError) as caught:
                ways.try_all("fixture")
        self.assertIs(caught.exception, first)
        self.assertCountEqual(calls, names)
        self.assertFalse(any(folder.exists() for folder in folders))
        self.assertCountEqual(output, ["ok    files", "ok    ready", "FAIL  missed",
                                       "FAIL  check raised ValueError: error1 — first",
                                       "FAIL  check raised OSError: error2 — second"])

    def test_no_matching_ordinary_scenarios(self):
        with patch.object(ways, "WAYS", {}), patch.object(ways, "try_way") as run, \
                patch("builtins.print") as report:
            self.assertEqual(ways.try_all("fixture", only="absent"), [])
            run.assert_not_called()
            report.assert_not_called()

    def test_empty(self):
        self.assertEqual(self.exercise([]), ([], []))

    def test_exceptions_propagate_after_cleanup(self):
        with self.assertRaisesRegex(OSError, "no process"):
            self.exercise(["broken"], broken=True)


if __name__ == "__main__":
    unittest.main()
