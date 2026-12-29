"""Isolation, history shape and error reporting within one scenario run."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import runpy
import tempfile
import threading
import unittest
from unittest.mock import patch

runner = runpy.run_path(str(Path(__file__).with_name("whole-way.py")))
World = runner["World"]
Snapshot = runner["Snapshot"]


class Project(World):
    def __init__(self, root, source):
        self.root = tempfile.mkdtemp(dir=root)
        self.env = dict(os.environ, GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_SYSTEM=os.devnull,
                        GIT_AUTHOR_NAME="Fixture", GIT_COMMITTER_NAME="Fixture",
                        GIT_AUTHOR_EMAIL="test@example.org", GIT_COMMITTER_EMAIL="test@example.org")
        self.make_standards(source)

    def history(self):
        return self.git("log", "--format=%T %s", "refs/heads/main", cwd=self.origin)


class History(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.source = self.root / "source"
        self.file = self.source / "templates/agents/config"
        self.file.parent.mkdir(parents=True)
        self.file.write_text("header\n# original\n")
        self.shared = Snapshot(self.source, self.root)

    def test_isolated_repositories_match_original_history(self):
        original = Project(self.root, self.source)
        start = threading.Barrier(2)

        def load():
            start.wait(timeout=10)
            return Project(self.root, self.shared)

        with patch.object(Project, "build_history", autospec=True,
                          side_effect=World.build_history) as build:
            with ThreadPoolExecutor(2) as pool:
                a, b = [f.result(timeout=30) for f in [pool.submit(load), pool.submit(load)]]
            self.assertEqual(build.call_count, 1)
        for copy in (a, b):
            self.assertEqual(copy.history(), original.history())
            self.assertEqual(copy.git("rev-list", "refs/heads/main", cwd=copy.origin).splitlines(),
                             [copy.new, copy.old])
        a.git("update-ref", "refs/heads/main", a.old, cwd=a.origin)
        Path(a.origin, "config").write_text("")
        self.assertTrue(Path(b.origin, "config").read_text())
        self.assertEqual(b.history(), original.history())
        self.file.write_text("header\n# changed\n")
        changed = Project(self.root, Snapshot(self.source, self.root))
        self.assertNotEqual(changed.history(), original.history())

    def test_single_project_skips_copy_but_paired_scenarios_share(self):
        run = runner["try_all"]
        pair = runner["WITH_EVERY_FILE"][0]
        with patch.dict(run.__globals__, WAYS={"single": None, pair: None}), \
                patch.dict(run.__globals__, try_way=lambda src, folder, name:
                           self.assertEqual(isinstance(src, Snapshot), name == pair) or []), \
                redirect_stdout(StringIO()):
            for name in ("single", pair):
                self.assertEqual(run(self.source, name), [])

    def test_both_template_revisions_have_expected_contents(self):
        project = Project(self.root, self.shared)
        for ref, expected in ((project.old, "header\n# original (before)"),
                              (project.new, "header\n# original")):
            contents = project.git("show", ref + ":templates/agents/config", cwd=project.origin)
            self.assertEqual(contents, expected)

    def test_published_snapshot_has_no_background_maintenance(self):
        trace = self.root / "transfer.jsonl"

        class Traced(Project):
            def git(self, *args, cwd=None, may_fail=False):
                if args[0] in ("push", "fetch"):
                    with patch.dict(self.env, GIT_TRACE2_EVENT=str(trace)):
                        return super().git(*args, cwd=cwd, may_fail=may_fail)
                return super().git(*args, cwd=cwd, may_fail=may_fail)

        copy = Traced(self.root, self.shared)
        events = [json.loads(line) for line in trace.read_text().splitlines()]
        commands = [event["name"] for event in events if event["event"] == "cmd_name"]
        self.assertTrue({"push", "fetch"}.intersection(commands), commands)
        self.assertFalse({"maintenance", "gc"}.intersection(commands), commands)
        self.assertFalse(list(Path(copy.origin).rglob("*.lock")))
        self.assertEqual(copy.git("fsck", "--full", cwd=copy.origin), "")

    def test_failed_setup_does_not_publish_partial_history(self):
        with patch.object(Project, "build_history", side_effect=OSError("interrupted")):
            with self.assertRaises(OSError):
                Project(self.root, self.shared)
        self.assertEqual(Project(self.root, self.shared).history(), Project(self.root, self.source).history())

    def test_setup_errors_do_not_hide_other_scenarios_or_count_as_detections(self):
        run = runner["try_all"]
        output = StringIO()
        with patch.dict(run.__globals__, WAYS={"one": None, "two": None},
                        World=unittest.mock.Mock(side_effect=OSError("setup")),
                        try_way=lambda s, f, n: [(n, "broken", [])]), redirect_stdout(output):
            with self.assertRaisesRegex(RuntimeError, "files.*setup"):
                run(self.source)
        self.assertNotIn("FAIL  files", output.getvalue())
        for name in ("one", "two"):
            self.assertIn("FAIL  " + name, output.getvalue())

    def test_halves_keep_both_setup_failures_and_sibling_results(self):
        split = runner["halved"]
        def prepare(source, root, work):
            if len(work) == 1 and work[0][1] == "left":
                raise OSError("setup-left")
            def check():
                raise runner["Broken"]("failed-" + work[-1][1])
            return unittest.mock.Mock(log=["details"]), check

        with patch.dict(split.__globals__, files_way=prepare):
            with self.assertRaises(RuntimeError) as error:
                split(self.shared, self.root, [("add", "left"), ("add", "right")])
        self.assertIn("setup-left", str(error.exception))
        self.assertIn("failed-right", str(error.exception))
        self.assertIn("details", str(error.exception))
        self.assertIn("in prepare", str(error.exception))
