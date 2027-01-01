"""Fault checks report as completed, but the final list stays reproducible."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
import io
from unittest.mock import patch


spec = importlib.util.spec_from_file_location("ways", Path(__file__).with_name("whole-way.py"))
ways = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ways)


class FailureBoundaries(unittest.TestCase):
    def test_nonzero_worker_exit_keeps_only_the_final_partition(self):
        for status in (7, 75, 0, -9):
            def launch(command, **options):
                Path(command[3]).write_text(json.dumps([["ok"], ["error"], ["unfinished"]]))
                return subprocess.CompletedProcess(command, status, "", "")
            done, failed = set(), set()
            with self.subTest(status=status), patch("subprocess.run", side_effect=launch):
                code = ways.run_candidate([sys.executable, "checker"], ["ok", "error", "unfinished"],
                                          passed_controls=done, confirmed=failed)
                self.assertEqual(code, 1)
                expected = ({"ok"}, {"error"}) if status > 0 else (set(), set())
                self.assertEqual((done, failed), expected)

    def test_bad_control_records_never_grant_partial_credit(self):
        for record in ('[["a"], [], ["b"], []]', '[["a"], [], "b"]',
                       '[["a"], [], [["b"]]]', '[["a"], [], ["b", "b"]]'):
            def launch(command, **options):
                Path(command[3]).write_text(record)
                return subprocess.CompletedProcess(command, 1)
            done, failed = set(), set()
            with self.subTest(record=record), patch("subprocess.run", side_effect=launch):
                code = ways.run_candidate([sys.executable, "checker"], ["a", "b"],
                                          passed_controls=done, confirmed=failed)
                self.assertEqual((code, done, failed), (1, set(), set()))

    def test_final_record_read_errors_reach_the_caller_without_credit(self):
        for probe in (False, True):
            for raw, kind in ((b"{", json.JSONDecodeError), (bytes([255]), UnicodeDecodeError),
                              (None, IsADirectoryError)):
                def launch(command, **options):
                    record = Path(command[3])
                    if raw is None:
                        record.mkdir()
                    else:
                        record.write_bytes(raw)
                    return subprocess.CompletedProcess(command, 1, "", "")
                done, failed = set(), set()
                with self.subTest(probe=probe, kind=kind), patch("subprocess.run", side_effect=launch):
                    with self.assertRaises(kind):
                        ways.run_candidate([sys.executable, "checker"], ["a"],
                                           probe_fd=5 if probe else None,
                                           passed_controls=done, confirmed=failed)
                    self.assertEqual((done, failed), (set(), set()))

    def test_old_result_abbreviations_remain_unambiguous(self):
        for flag in ("--r", "--re", "--res", "--result"):
            with self.subTest(flag=flag):
                result = subprocess.run([sys.executable, "-B", ways.__file__, flag, "log", "--help"],
                                        text=True, capture_output=True, timeout=15)
                self.assertEqual(result.returncode, 0, result.stderr)

    def test_worker_exit_cannot_silently_complete_a_check(self):
        for status in (0, None, 7):
            def stop(name):
                raise SystemExit(status)
            with ways.concurrent.futures.ThreadPoolExecutor(1) as pool, self.assertRaises(SystemExit) as caught:
                list(ways.completed(pool, ["test"], stop, None, "control"))
            self.assertEqual(caught.exception.code, status or 1)

    def test_worker_exit_keeps_the_original_signal_and_reports_siblings(self):
        signal = SystemExit(0)
        def run(name):
            if name == "early":
                raise signal
            return []
        results = []
        with ways.concurrent.futures.ThreadPoolExecutor(1) as pool, self.assertRaises(SystemExit) as caught:
            results.extend(ways.completed(pool, ["early", "finished"], run, None, "control"))
        self.assertEqual(results, [("finished", [])])
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(signal.code, 0)
        self.assertIs(caught.exception.__cause__, signal)

    def test_collector_interruption_marks_only_unreported_work(self):
        def interrupt(futures):
            yield next(iter(futures))
            raise KeyboardInterrupt
        with tempfile.TemporaryDirectory() as history, ways.concurrent.futures.ThreadPoolExecutor(1) as pool, \
                patch.object(ways.concurrent.futures, "as_completed", interrupt):
            with self.assertRaises(KeyboardInterrupt):
                list(ways.completed(pool, ["done", "other"], lambda name: None, history, "first"))
            self.assertFalse(ways.retry_hint(history, "first", "done"))
            self.assertTrue(ways.retry_hint(history, "first", "other"))
            self.assertFalse(ways.retry_hint(history, "second", "other"))

    def test_interrupted_controls_only_prioritize_unfinished_work(self):
        def interrupt(*args, passed_controls, **kwargs):
            passed_controls.add("done")
            raise KeyboardInterrupt
        with tempfile.TemporaryDirectory() as history, patch.object(ways, "run_candidate", interrupt):
            ways.retry_hint(history, "control", "done", True)
            with self.assertRaises(KeyboardInterrupt):
                ways.failed_controls(None, "control", ["check"], ["done", "other"], history=history)
            self.assertFalse(ways.retry_hint(history, "control", "done"))
            self.assertTrue(ways.retry_hint(history, "control", "other"))

    def test_report_separates_confirmed_failures_from_unfinished_controls(self):
        from integration_gate import control_diagnostics
        lines = list(control_diagnostics({"crash", "broken"}, {"broken", "earlier"}, "candidate"))
        self.assertEqual(lines, ["candidate (confirmed failures): broken",
                                 "candidate (unfinished checks): crash"])

    def test_child_exit_prioritizes_unfinished_without_confirming_a_fault(self):
        def stopped(*args, passed_controls, **kwargs):
            passed_controls.add("done")
            return 1
        confirmed = set()
        with tempfile.TemporaryDirectory() as history, patch.object(ways, "run_candidate", stopped):
            failed = ways.failed_controls(None, "control", ["check"], ["done", "other"],
                                          confirmed=confirmed, history=history)
            self.assertEqual(failed, {"other"})
            self.assertFalse(confirmed)
            self.assertFalse(ways.retry_hint(history, "control", "done"))
            self.assertTrue(ways.retry_hint(history, "control", "other"))

    def test_file_worker_keeps_original_error(self):
        original = PermissionError("fixture cannot be read")
        with patch.object(ways, "World", side_effect=original), patch.object(ways, "check_workers",
                return_value={"capacity": lambda: 1, "inherited": lambda: True}):
            with self.assertRaises(PermissionError) as caught:
                ways.try_all(".", ["files"])
        self.assertIs(caught.exception, original)

    def test_failed_reader_can_report_to_stderr_and_fall_back(self):
        closed = io.StringIO()
        closed.close()
        probe = next(iter(ways.SHELL_PROBES))
        workers = {"capacity": lambda: 1, "worker": tempfile.TemporaryFile}
        with patch.object(ways, "shell_inputs", side_effect=OSError("cannot read source")), \
                patch.object(ways, "check_workers", return_value=workers), \
                patch.object(ways, "broken", return_value=None) as fallback, \
                patch("sys.stdout", closed), patch("sys.stderr", io.StringIO()) as output:
            missed = ways.prove(".", {"fixture": (probe, "x.sh", "a", "b")}, shared=set())
        self.assertEqual(missed, ["fixture"])
        fallback.assert_called_once()
        self.assertIn("OSError: cannot read source", output.getvalue())

    def test_retry_belongs_to_the_same_base_and_heads(self):
        import contextlib
        import stack
        calls = []
        def run(command, cwd, **kwargs):
            if command[0] != "git":
                calls.append(cwd.name)
                if len(calls) == 2:
                    raise RuntimeError("interrupted")
        def output(*args):
            if "write-tree" in args:
                return args[2].name
            return "." if "--git-common-dir" in args else ""
        with tempfile.TemporaryDirectory() as tmp, patch.object(stack, "ROOT", Path(tmp)), \
                patch.object(stack, "checkout", lambda root, name, head: contextlib.nullcontext(root/head)), \
                patch.object(stack, "source_checks"), patch.object(stack, "group_runner", return_value=None), \
                patch.object(stack, "output", output), patch.object(stack, "early", return_value=True), \
                patch.object(stack, "tree", lambda h: h), patch.object(stack.subprocess, "run", run), \
                patch.object(stack, "rev", lambda h: "" if h.endswith("^{tree}") else h):
            with self.assertRaises(RuntimeError):
                stack.verify("base", ["first", "second"], False)
            stack.verify("other", ["first", "second"], False)
            stack.verify("base", ["first", "third"], False)
            stack.verify("base", ["first", "second"], False)
        self.assertEqual(calls, ["first", "second", "first", "second", "first", "third", "second", "first"])


class RunnerCompatibility(unittest.TestCase):
    def test_stdout_absent_at_startup(self):
        with patch("sys.stdout", None), patch("sys.stderr", io.StringIO()) as output:
            ways.announce("missing stdout")
        self.assertIn("missing stdout", output.getvalue())

    def test_worker_stdout_absent_at_startup(self):
        with patch("sys.stdout", None), patch("sys.stderr", io.StringIO()) as output:
            ways.report_exception("probe", ValueError("worker failed"))
        self.assertIn("worker failed", output.getvalue())

    def test_closed_diagnostic_stream_preserves_error_on_stdout(self):
        closed = io.StringIO()
        closed.close()
        with patch("sys.stderr", closed), patch("sys.stdout", io.StringIO()) as output:
            ways.announce("failed probe", diagnostic=True)
        self.assertIn("failed probe", output.getvalue())

    def test_closed_progress_preserves_worker_error_on_stderr(self):
        closed = io.StringIO()
        closed.close()
        with patch("sys.stdout", closed), patch("sys.stderr", io.StringIO()) as output:
            ways.report_exception("probe", ValueError("worker failed"))
        self.assertIn("worker failed", output.getvalue())

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        source = Path(ways.__file__).resolve()
        home = patch.dict(os.environ, HOME=folder.name)
        home.start()
        self.addCleanup(home.stop)
        self.checker = Path(folder.name) / source.name
        self.checker.write_bytes(source.read_bytes())
        self.worker = self.checker.with_name("check_workers.py")
        self.command = [sys.executable, "-B", str(self.checker), "--standards", str(source.parents[1])]

    def invoke(self, *args, status=0):
        result = subprocess.run([*self.command, *args], text=True, capture_output=True, timeout=30)
        self.assertEqual(result.returncode, status, result.stderr)
        self.assertNotIn("Traceback", result.stderr)
        return result

    def test_standalone_commands_never_initialize_workers(self):
        self.worker.write_text("raise RuntimeError('unexpected worker initialization')")
        self.invoke("--help")
        self.invoke("--text-probe", ways.TEXT_WAY)
        self.invoke("--shell-probe", "one source of names")
        error = self.invoke("--only", "unknown", status=1)
        self.assertIn("no such way: unknown", error.stderr)

    def test_selection_with_the_original_worker_interface(self):
        self.worker.write_text("from contextlib import nullcontext as worker\n"
                               "def inherited(): return False\n"
                               "def capacity(): return 1\n")
        for flags in ([], ["--full"]):
            result = self.invoke(*flags, "--only", "one source of names")
            self.assertIn("ok    one source of names", result.stdout)

    def test_worker_failure_is_not_replaced_by_a_reporting_error(self):
        old = ("from contextlib import nullcontext as worker\n"
               "def inherited(): return True\ndef capacity(): return 1\n")
        source = self.checker.read_text()
        start = source.index("\n", source.index("def one_source_of_names("))
        fault = '\n    raise RuntimeError("worker failed")'
        self.checker.write_text(source[:start] + fault + source[start:])
        for companion in (old, Path(ways.__file__).with_name("check_workers.py").read_text()):
            self.worker.write_text(companion)
            for flags in ([], ["--full"]):
                result = subprocess.run([*self.command, *flags, "--only", "one source of names"],
                                        text=True, capture_output=True, timeout=30)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("one source of names", result.stdout)
                self.assertTrue(result.stderr.rstrip().endswith("RuntimeError: worker failed"),
                                result.stderr)

    def test_concurrent_first_load_preserves_process_arguments(self):
        # Both invocations enter the loader before either returns.
        barrier = threading.Barrier(2)
        original = ways.load
        argv = sys.argv[:]
        previous = sys.modules.get("<run_path>")

        def load(path, name):
            barrier.wait(timeout=10)
            return original(path, name)

        with patch.object(ways, "load", load), ways.concurrent.futures.ThreadPoolExecutor(2) as pool:
            workers = list(pool.map(lambda _: ways.check_workers(), range(2)))
            self.assertIsNot(workers[0]["capacity"], workers[1]["capacity"])
        self.assertEqual(sys.argv, argv)
        self.assertIs(sys.modules.get("<run_path>"), previous)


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

    def test_broken_reporter_preserves_original_exception_and_sibling(self):
        from concurrent.futures import ThreadPoolExecutor

        seen = []
        def check(name):
            if name == "first":
                raise ValueError("original")
            return "finished"

        with ThreadPoolExecutor(max_workers=1) as pool, \
                patch.object(ways, "load", side_effect=OSError("reporter unavailable")), \
                self.assertRaisesRegex(ValueError, "original"):
            seen.extend(ways.completed(pool, ["first", "second"], check, None, "test"))
        self.assertEqual(seen, [("second", "finished")])

    def test_multiple_exceptions_propagate_in_original_order(self):
        second = threading.Event()
        output = []

        def run(args, *unused):
            if "slow" in args:
                self.assertTrue(second.wait(3))
                raise ValueError("first fault")
            raise OSError("context " * 60 + "\nsecond fault")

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

    def test_closed_progress_stream_does_not_stop_collection(self):
        error = ValueError("late worker failure")
        def outcomes(*args):
            yield "first", []
            raise error

        with patch.object(ways, "completed", outcomes), \
                patch("builtins.print", side_effect=BrokenPipeError("closed")), \
                self.assertRaises(ValueError) as caught:
            ways.try_all("fixture", ["first", "second"])
        self.assertIs(caught.exception, error)

    def test_unavailable_summary_preserves_worker_error(self):
        error = ValueError("original")
        def outcomes(*args):
            yield "first", [("first", "failed", [])]
            raise error

        with patch.object(ways, "WAYS", dict.fromkeys(["first", "second"])), \
                patch.object(ways, "completed", outcomes), \
                patch.object(ways, "report_failures", side_effect=OSError("report unavailable")), \
                self.assertRaises(ValueError) as caught:
            ways.try_all("fixture", ["first", "second"])
        self.assertIs(caught.exception, error)

    def test_gate_keeps_details_when_later_phase_raises(self):
        original_load = ways.load

        def load(path, name):
            # A failed comparison falls back to loading the revised checker.
            # Raise there, after the first phase has recorded its failures.
            if name == "new":
                raise error
            if Path(path).name == "faults.py":
                return ways.SimpleNamespace(FAULTS={})
            return original_load(path, name)

        for flags in ([], ["--full"]):
            error = RuntimeError("later phase")
            output = []
            with patch.object(ways, "cases_of", return_value=set()), \
                    patch.object(ways, "asks_of_user", return_value=0), \
                    patch.object(ways, "load", load), patch.object(ways, "try_all", return_value=[
                        ("ordinary", "reason", ["trace line"])]), \
                    patch.object(ways.os.path, "isfile", side_effect=OSError("cannot compare")), \
                    patch.object(sys, "argv", ["checker", "--gate", "fixture", *flags]), \
                    patch("builtins.print", side_effect=lambda line, **kw: output.append(line)):
                with self.assertRaises(RuntimeError) as caught:
                    ways.main()
                self.assertIs(caught.exception, error)
                self.assertEqual(output.count("\nordinary\n  reason"), 1)
                self.assertEqual(output.count("    trace line"), int(bool(flags)))
                output.clear()
                with self.assertRaises(RuntimeError):
                    ways.gate("fixture")
                self.assertEqual(output.count("\nordinary\n  reason"), 1)
                self.assertNotIn("    trace line", output)
                with patch.object(ways, "report_failures", side_effect=OSError("report unavailable")), \
                        self.assertRaises(RuntimeError) as failed:
                    ways.gate("fixture")
                self.assertIs(failed.exception, error)

    def test_concurrent_reporting_is_local_to_each_invocation(self):
        barrier = threading.Barrier(2)
        original = ways.argparse.ArgumentParser.parse_args
        detail = threading.local()
        logs = {False: [], True: []}

        def parse(parser):
            return original(parser, ["--full"] if detail.full else [])

        def run(full):
            detail.full = full
            with self.assertRaises(RuntimeError):
                ways.main()

        def run_group(*args):
            barrier.wait(timeout=5)
            yield "files", [("failed", "reason", ["trace"])]
            raise RuntimeError("interrupted")

        with patch.object(ways.argparse.ArgumentParser, "parse_args", parse), \
                patch.object(ways, "completed", run_group), \
                patch("builtins.print", side_effect=lambda line, **kw: logs[detail.full].append(line)), \
                ways.concurrent.futures.ThreadPoolExecutor(2) as pool:
            list(pool.map(run, [False, True]))
        for full, lines in logs.items():
            self.assertEqual(lines.count("    trace"), int(full))
            self.assertEqual(lines.count("\nfailed\n  reason"), 1)

    def test_summary_order_is_independent_of_completion(self):
        def reversed_results(*args):
            for name in ("second", "first"):
                yield name, [(name, "failed", [])]

        output = []
        with patch.object(ways, "WAYS", dict.fromkeys(["first", "second"])), \
                patch.object(ways, "completed", reversed_results), \
                patch("builtins.print", side_effect=lambda line, **kw: output.append(line)):
            failures = ways.try_all("fixture", ["first", "second"])
        self.assertEqual(output, ["FAIL  second", "FAIL  first"])
        self.assertEqual([name for name, *_ in failures], ["first", "second"])

    def test_missing_retry_snapshot_does_not_prevent_ordinary_checks(self):
        def check(tree, only, mode, progress, history):
            self.assertIsNone(history)
            raise RuntimeError("ordinary checks reached")
        with tempfile.TemporaryDirectory() as folder, patch.object(ways, "try_all", check), \
                patch("sys.stdout", io.StringIO()) as output, patch("sys.stderr", io.StringIO()) as warnings, \
                patch.object(ways, "snapshot_key", side_effect=OSError("snapshot unavailable")):
            with self.assertRaisesRegex(RuntimeError, "ordinary checks reached"):
                ways.gate(str(Path(ways.__file__).resolve().parents[1]), fault_cache=folder)

        self.assertIn("Retry order unavailable: OSError: snapshot unavailable", warnings.getvalue())
        self.assertNotIn("AGAINST  fixture snapshot unavailable", output.getvalue())
        self.assertIn("RuntimeError: ordinary checks reached", output.getvalue())

    def test_closed_output_at_gate_entry_preserves_worker_failure(self):
        import io
        stream = io.StringIO()
        stream.close()
        with patch.object(sys, "stdout", stream), patch.object(sys, "stderr", io.StringIO()), \
                patch.object(ways, "try_all", side_effect=RuntimeError("worker reached")):
            with self.assertRaisesRegex(RuntimeError, "worker reached"):
                ways.gate(str(Path(ways.__file__).resolve().parents[1]))

    def test_gate_retry_hints_follow_inputs_not_report_wording(self):
        seen = []
        def check(tree, only, mode, progress, history):
            seen.append(ways.retry_hint(history, "base checker", "first"))
            ways.retry_hint(history, "base checker", "first", True)
            raise RuntimeError("interrupted")

        with tempfile.TemporaryDirectory() as folder, patch.object(ways, "try_all", check), \
                patch.object(ways, "snapshot_key", side_effect=["tree-a", "tree-a", "tree-b"]), \
                patch("builtins.print"):
            root = Path(folder)
            for report in ("initial", "reworded", "reworded"):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    ways.gate(str(Path(ways.__file__).resolve().parents[1]), report,
                              root / "progress", root / "cache")
        self.assertEqual(seen, [False, True, False])

    def test_explicit_retry_folder_does_not_mix_comparisons(self):
        seen = []
        def check(tree, only, mode, progress, history):
            seen.append(ways.retry_hint(history, "base checker", "first"))
            ways.retry_hint(history, "base checker", "first", True)
            raise RuntimeError("interrupted")

        with tempfile.TemporaryDirectory() as folder, patch.object(ways, "try_all", check), \
                patch.object(ways, "snapshot_key", side_effect=["tree-a", "tree-a", "tree-b"]), \
                patch("builtins.print"):
            root = Path(folder)
            for report in ("initial", "reworded", "reworded"):
                with self.assertRaisesRegex(RuntimeError, "interrupted"):
                    ways.gate(str(Path(ways.__file__).resolve().parents[1]), report,
                              history=root / "shared")
        self.assertEqual(seen, [False, True, False])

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
