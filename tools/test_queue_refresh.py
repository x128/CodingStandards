"""Offline regression tests for the first two scans and their acknowledgement."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / "templates/review/lib/standards-issue.sh"
STAMP = "2026-01-01T00:00:00Z"


def issue(count, state="closed"):
    return [dict(number=2, title="Task", state=state, comments=count, labels=[],
                 body=None, updated_at=STAMP)]


def comment(number, text):
    return dict(issue_url="https://api.github.com/repos/a/b/issues/2", id=number,
                body=text, updated_at=STAMP)


class Refresh(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.state = self.root / "state"
        for name, script in {
            "git": 'echo a/b',
            "gh": """case "$1" in
  repo) echo PRIVATE ;;
  api) read -r n < index; cat "$n" || exit 1; echo "$((n+1))" > index ;;
  *) exit 2 ;;
esac""",
        }.items():
            tool = self.root / name
            tool.write_text("#!/bin/sh\n" + script + "\n")
            tool.chmod(0o700)

    def scan(self, pages, *mode, fails=False):
        (self.root / "index").write_text("0\n")
        for i, page in enumerate(pages):
            (self.root / str(i)).write_text(json.dumps([page]))
        result = subprocess.run([SCRIPT, "--changes", self.state, *mode], cwd=self.root,
                                env=dict(PATH=str(self.root) + os.pathsep + os.environ["PATH"],
                                         HOME=str(self.root)), capture_output=True, text=True, timeout=10)
        if fails:
            self.assertNotEqual(result.returncode, 0)
            self.assertIn("Queue unknown", result.stderr)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def test_new_feedback_on_closed_issue_survives_interrupted_confirmation(self):
        old = [comment(3, "old")]
        new = old + [comment(4, "blocker")]
        self.scan([issue(1), old, new, issue(2)], fails=True)
        stable = [issue(2), new, new, issue(2)]
        self.assertEqual(self.scan(stable)["changes"], ["2/4"])
        replay = self.scan(stable)
        self.assertEqual(replay["changes"], ["2/4"])
        self.assertEqual(self.scan(stable, replay["token"])["changes"], [])

    def test_new_feedback_after_first_comment_fetch_failed(self):
        self.scan([issue(0)], fails=True)
        comments = [comment(4, "blocker")]
        result = self.scan([issue(1), comments, comments, issue(1)])
        self.assertEqual(result["changes"], ["2", "2/4"])

    def test_retry_ignores_only_unchanged_closed_history(self):
        self.scan([issue(1)], fails=True)
        old = [comment(3, "old")]
        changed = issue(1)
        changed[0]["labels"] = [{"name": "urgent"}]
        result = self.scan([changed, old, old, changed])
        self.assertEqual(result["changes"], ["2", "2/3"])

    def test_closed_issue_disappears_before_retry(self):
        self.scan([issue(1)], fails=True)
        result = self.scan([[], [], [], []])
        self.assertEqual(result["removed"], ["2"])

    def test_edit_during_first_scan_with_stable_count_and_parent(self):
        comments = [comment(3, "old"), comment(4, "edited")]
        comments[1]["updated_at"] = "2099-01-01T00:00:00Z"
        pages = [issue(2), comments, comments, issue(2)]
        first = self.scan(pages)
        self.assertEqual(first["changes"], ["2/4"])
        replay = self.scan(pages)
        self.assertEqual(replay["changes"], ["2/4"])
        self.assertEqual(self.scan(pages, replay["token"])["changes"], [])

    def test_recent_edit_without_change_in_issue_metadata(self):
        self.scan([issue(2)], fails=True)
        comments = [comment(3, "old"), comment(4, "edited")]
        comments[1]["updated_at"] = "2099-01-01T00:00:00Z"
        result = self.scan([issue(2), comments, comments, issue(2)])
        self.assertEqual(result["changes"], ["2/4"])

    def test_interrupted_upgrade_preserves_earlier_open_ids(self):
        marker = self.root / ".state.initial"
        marker.write_text(json.dumps(dict(queue_start="a/b", ids=["2"])))
        self.scan([issue(1)], fails=True)
        comments = [comment(3, "old")]
        result = self.scan([issue(1), comments, comments, issue(1)])
        self.assertEqual(result["changes"], ["2", "2/3"])
        self.assertFalse(marker.exists())

    def test_retry_without_changes_ignores_closed_history(self):
        self.scan([issue(1)], fails=True)
        old = [comment(3, "old")]
        self.assertEqual(self.scan([issue(1), old, old, issue(1)])["changes"], [])

    def test_failed_first_comment_fetch_keeps_observed_open_issue(self):
        self.scan([issue(1, "open")], fails=True)
        comments = [comment(3, "reported")]
        result = self.scan([issue(1), comments, comments, issue(1)])
        self.assertEqual(result["changes"], ["2", "2/3"])

    def test_reopened_during_confirmation_then_closed_again(self):
        comments = [comment(3, "reported")]
        self.scan([issue(1), comments, comments, issue(1, "open")], fails=True)
        result = self.scan([issue(1), comments, comments, issue(1)])
        self.assertEqual(result["changes"], ["2", "2/3"])

    def test_comment_arriving_between_issue_and_comment_reads(self):
        new = [comment(4, "blocker")]
        self.scan([issue(0), new, new, issue(1)], fails=True)
        result = self.scan([issue(1), new, new, issue(1)])
        self.assertEqual(result["changes"], ["2", "2/4"])

    def test_unchanged_closed_history_stays_out_of_queue(self):
        old = [comment(3, "old")]
        self.assertEqual(self.scan([issue(1), old, old, issue(1)])["changes"], [])

    def test_open_then_closed_is_not_hidden_by_retry(self):
        self.scan([issue(0, "open"), [], [], issue(0)], fails=True)
        self.assertEqual(self.scan([issue(0), [], [], issue(0)])["changes"], ["2"])


if __name__ == "__main__":
    unittest.main()
