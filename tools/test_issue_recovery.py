"""Exercise the real entry points without a GitHub account or an external tracker."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
CLI = ROOT / "create-issue"
HELPER = ROOT / "templates/review/lib/standards-issue.sh"


class IssueRecovery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        gh = self.root / "gh"
        gh.write_text("#!/bin/sh\necho called >> calls\necho PUBLIC\n")
        gh.chmod(0o700)
        self.env = dict(PATH=tmp.name + os.pathsep + os.environ["PATH"], HOME=tmp.name,
                        GIT_CONFIG_GLOBAL=os.devnull, GIT_CONFIG_NOSYSTEM="1")
        self.command("git", "init", "-q")
        (self.root / "draft.md").write_text("Synthetic issue body")

    def command(self, *args, code=0, **env):
        result = subprocess.run(args, cwd=self.root, env={**self.env, **env}, text=True,
                                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=15)
        self.assertEqual(result.returncode, code, result.stdout)
        return result.stdout

    def test_missing_target_distinguishes_submission_and_closure(self):
        missing = self.command(HELPER, "Example", "draft.md", code=1)
        self.assertIn("git config --global standards.issues", missing)
        self.assertIn("create-issue --resume", missing)
        self.assertNotIn("For the user", missing)
        saved = self.command(CLI, "--draft", "Example", "draft.md")
        self.assertIn("Missing standards.issues", saved)
        self.assertIn("Local only", saved)
        self.assertNotIn("--retry", saved)
        self.command("git", "config", "--local", "standards.issues", "demo/private")
        restored = self.command(CLI, "--resume", code=1)
        self.assertNotIn("Missing standards.issues", restored)
        self.assertIn("--retry", restored)
        self.command("git", "config", "--local", "--unset", "standards.issues")
        close = self.command(HELPER, "--close", "3", "draft.md", code=1)
        self.assertIn("retry --close", close)
        self.assertNotIn("create-issue", close)
        self.assertFalse((self.root / "calls").exists())

    def test_resume_preserves_destination_and_draft(self):
        self.command("git", "config", "--local", "standards.issues", "demo/private")
        refused = self.command(HELPER, "Example", "draft.md", code=1, STACK_ISSUES="demo/other")
        self.assertIn("repository changed", refused)
        saved = self.command(CLI, "--draft", "Example", "draft.md")
        draft, = (self.root / ".git/standards-reports").glob("*.json")
        resumed = self.command(CLI, "--resume", code=1)
        for message in (saved, resumed):
            self.assertIn("--to NUMBER combined.md --from " + draft.stem, message)
            self.assertIn("--retry " + draft.stem, message)
        self.command("git", "config", "--local", "standards.issues", "demo/other")
        changed = self.command(CLI, "--resume", code=1)
        self.assertIn("Destination changed", changed)
        self.assertNotIn("--retry", changed)
        self.assertIn("original private destination", self.command(CLI, "--retry", draft.stem, code=1))
        self.assertFalse((self.root / "calls").exists())
        self.command("git", "config", "--local", "standards.issues", "demo/private")
        self.assertIn("not private", self.command(CLI, "--retry", draft.stem, code=1))
        self.assertEqual((self.root / "calls").read_text(), "called\n")
        self.assertEqual(json.loads(draft.read_text())["body"], "Synthetic issue body")
