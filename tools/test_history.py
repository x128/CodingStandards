"""Isolation, history shape and error reporting within one scenario run."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stdout
from io import StringIO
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
