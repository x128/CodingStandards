"""Run the actual low-space refusal in a throwaway checkout."""
import contextlib
import io
import os
import runpy
from pathlib import Path
import re
import shutil
import subprocess as sp
import tempfile
import unittest
import uuid
from unittest.mock import patch

REVIEW = Path(__file__).resolve().parents[1] / "templates/review"


class Outputs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        self.repo = home / "example.app"
        self.repo.mkdir()
        sp.run(["git", "init", "-q"], cwd=self.repo, check=True)
        shutil.copytree(REVIEW / "project", self.repo / ".review")
        self.config = self.repo / ".review/land.conf"
        self.config.write_text("LANDING=off\nMIN_FREE_GB=99999\n")
        session = str(uuid.uuid4())
        self.env = dict(PATH=os.environ["PATH"], HOME=str(home), CLAUDE_CODE_TMPDIR=str(home),
                        CLAUDE_CODE_SESSION_ID=session)
        project = re.sub("[^a-zA-Z0-9]", "-", str(self.repo))
        self.logs = home / f"claude-{os.getuid()}" / project / session / "tasks"
        self.logs.mkdir(parents=True)
        self.large = self.logs / "mine.output"
        self.large.write_bytes(b"private-data" * 100000)

    def review(self, low=True):
        result = sp.run(["bash", str(REVIEW / "lib/review.sh"), "--dry-run"], cwd=self.repo,
                        capture_output=True, text=True, timeout=20, env=self.env)
        out = result.stdout + result.stderr
        if low:
            self.assertEqual(result.returncode, 1, out[:300])
            self.assertIn("DISK LOW", out[:500])
        else:
            self.assertNotIn("DISK LOW", out)
        self.assertNotIn("private-data", out)
        return out

    def test_growing_output(self):
        before = self.large.stat()
        out = self.review()
        self.assertIn("Never read a running command’s own output to diagnose its growth", out)
        self.assertIn("Compare allocated sizes from metadata", out)
        self.assertIn("confirm which command owns it", out)
        after = self.large.stat()
        self.assertEqual((before.st_ino, before.st_size, before.st_mtime_ns),
                         (after.st_ino, after.st_size, after.st_mtime_ns))

    def test_only_own_output(self):
        foreign = self.logs.parents[1] / str(uuid.uuid4()) / "tasks"
        foreign.mkdir(parents=True)
        other = foreign / "foreign.output"
        other.write_bytes(b"x" * 2000000)
        (self.logs / "link.output").symlink_to(other)
        os.mkfifo(self.logs / "pipe.output")
        out = self.review()
        self.assertIn(str(self.large), out)
        self.assertNotIn("only they can", out)
        self.assertNotIn("foreign.output", out)
        self.assertEqual(out.count("Session output:"), 1)
        for name in ("link.output", "pipe.output"):
            self.assertIn(f'Unknown ownership: "{name}"', out)
            self.assertNotIn(str(self.logs / name), out)
        self.assertEqual(self.large.stat().st_size, 1200000)

    def test_session_launched_from_another_directory(self):
        start = self.repo / "subdirectory"
        start.mkdir()
        self.env["CLAUDE_PROJECT_DIR"] = str(start)
        moved = self.logs.parents[1].with_name(re.sub("[^A-Za-z0-9]", "-", str(start)))
        self.logs.parents[1].rename(moved)
        self.assertIn("mine.output", self.review())

    def test_small_log_cannot_hide_run_cleanup(self):
        self.large.write_text("x")
        out = self.review()
        self.assertIn(".review/runs", out)
        self.assertIn("completed tasks", out)

    def test_linked_directory_is_not_scanned(self):
        target = self.logs.with_name("elsewhere")
        self.logs.rename(target)
        self.logs.symlink_to(target)
        self.assertNotIn("mine.output", self.review())

    def test_redirected_temporary_root(self):
        alias = self.repo / "linked-temp"
        alias.symlink_to(self.repo.parent)
        self.env["CLAUDE_CODE_TMPDIR"] = str(alias)
        out = self.review()
        self.assertNotIn("mine.output", out)
        self.assertIn("No session output could be attributed", out)

    def test_two_sessions_without_identity(self):
        other = self.logs.parent.parent / str(uuid.uuid4()) / "tasks"
        other.mkdir(parents=True)
        second = other / "newer.output"
        second.write_bytes(b"private-data" * 200000)
        del self.env["CLAUDE_CODE_SESSION_ID"]
        out = self.review()
        self.assertIn("No session output could be attributed", out)
        self.assertNotIn("No allocated output files", out)
        for log in (self.large, second):
            self.assertNotIn(log.name, out)
            self.assertTrue(log.exists())
        self.assertIn("The loop goes on", out)

    def test_unknown_session(self):
        for value in ("", "..", str(uuid.uuid4())):
            self.env["CLAUDE_CODE_SESSION_ID"] = value
            out = self.review()
            self.assertNotIn("mine.output", out)
            self.assertIn("No session output could be attributed", out)
            self.assertNotIn("only they can", out)
            self.assertIn("The loop goes on", out)

    def test_failed_directory_measurement_is_not_zero(self):
        tool = self.repo / "du"
        tool.write_text("#!/bin/sh\necho '0 runs'\nexit 1\n")
        tool.chmod(0o700)
        self.env["PATH"] = str(self.repo) + os.pathsep + self.env["PATH"]
        out = self.review()
        self.assertIn("size is unknown", out)
        self.assertNotIn("occupies 0 MB", out)
        self.assertIn("mine.output", out)

    def test_fast_measurement_reports_allocated_size(self):
        tool = self.repo / "du"
        tool.write_text("#!/bin/sh\necho '524288 runs'\n")
        tool.chmod(0o700)
        self.env["PATH"] = str(self.repo) + os.pathsep + self.env["PATH"]
        self.assertIn(".review/runs occupies 512 MB across all tasks", self.review())

    def test_slow_measurement_does_not_delay_refusal(self):
        tool = self.repo / "du"
        tool.write_text("#!/bin/sh\nexec python3 -c 'import time; time.sleep(3); print(1024)'\n")
        tool.chmod(0o700)
        self.env["PATH"] = str(self.repo) + os.pathsep + self.env["PATH"]
        out = self.review()
        self.assertIn("size is unknown", out)
        self.assertIn("mine.output", out)
        self.assertIn("The loop goes on", out)

    @unittest.skipIf(os.geteuid() == 0, "root can read through directory permissions")
    def test_unreadable_directory_during_real_refusal(self):
        mode = self.logs.stat().st_mode
        self.logs.chmod(0)
        try:
            out = self.review()
        finally:
            self.logs.chmod(mode)
        self.assertIn("Partial session inventory", out)
        self.assertIn("Session inventory incomplete", out)
        self.assertNotIn("No allocated output files", out)
        self.assertIn("The loop goes on", out)
        self.assertTrue(self.large.exists())

    def test_only_shared_files_are_not_an_empty_inventory(self):
        os.link(self.large, self.repo / "shared")
        out = self.review()
        self.assertIn("Partial session inventory", out)
        self.assertNotIn("No allocated output files", out)
        self.assertIn('Unknown ownership: "mine.output"', out)
        self.assertNotIn("Session output:", out)
        self.assertEqual(self.large.stat().st_nlink, 2)

    def test_mixed_outputs_keep_known_sizes_without_following_links(self):
        (self.logs / "unknown.output").symlink_to(self.repo / "absent")
        out = self.review()
        self.assertIn("Partial session inventory", out)
        self.assertIn("mine.output", out)
        self.assertIn(f"{self.large.stat().st_blocks * 512} bytes allocated", out)
        self.assertIn('Unknown ownership: "unknown.output"', out)
        self.assertEqual(out.count("Session output:"), 1)
        self.assertNotIn("absent", out)
        self.assertIn("completed tasks", out)

    def test_unknown_names_are_escaped_and_bounded(self):
        for i in range(7):
            (self.logs / f"unsafe\n{i}.output").symlink_to(self.large)
        out = self.review()
        self.assertEqual(out.count('Unknown ownership: "unsafe\\n'), 5)
        self.assertIn("Other outputs with unknown ownership: 2", out)
        self.assertEqual(out.count("Session output:"), 1)
        self.assertNotIn("private-data", out)

    def test_empty_is_complete(self):
        self.large.unlink()
        out = self.review()
        self.assertIn("No allocated output files", out)
        self.assertNotIn("incomplete", out)
        self.assertIn("recordings", out)
        self.assertIn("landed tasks", out)

    def test_ranked_outputs_and_totals(self):
        for i in range(7):
            (self.logs / f"{i}.output").write_bytes(b"x" * 10000)
        out = self.review()
        self.assertEqual(out.count("Session output:"), 5)
        self.assertIn("8 files", out)
        self.assertIn("mine.output", out)
        self.assertNotIn("incomplete", out)

    def test_metadata_failure_keeps_known_results(self):
        helper = runpy.run_path(str(REVIEW / "lib/session_outputs.py"))
        with os.scandir(self.logs) as real:
            known = next(real)
        missing = unittest.mock.Mock(name="missing")
        missing.name = "missing.output"
        missing.stat.side_effect = FileNotFoundError()
        output = io.StringIO()
        entries = contextlib.nullcontext(iter([missing, known]))
        with patch.dict(os.environ, dict(self.env, CLAUDE_PROJECT_DIR=str(self.repo))), \
                patch("os.scandir", return_value=entries), contextlib.redirect_stdout(output):
            self.assertFalse(helper["report"]())
        self.assertIn("Partial session inventory", output.getvalue())
        self.assertIn("mine.output", output.getvalue())

    def test_enough_space(self):
        self.config.write_text("LANDING=off\nMIN_FREE_GB=0\n")
        out = self.review(False)
        self.assertNotIn("mine.output", out)
        self.assertNotIn("Session inventory", out)
        self.assertNotIn("Session output:", out)


if __name__ == "__main__":
    unittest.main()
