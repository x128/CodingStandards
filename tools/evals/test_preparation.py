"""Exercise preparation order with throwaway Git repositories and invented inputs."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import unseen


class Preparation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "work"
        self.root.mkdir()
        root = patch.object(unseen, "ROOT", self.root)
        root.start()
        self.addCleanup(root.stop)
        self.run_git("init", "-q")
        self.run_git("config", "user.name", "Test")
        self.run_git("config", "user.email", "test@example.invalid")
        self.run_git("config", "commit.gpgsign", "false")
        self.base = self.commit("base")
        self.cases = self.root.parent / "input.scripts.json"
        self.cases.write_text("[]")
        self.issue = self.root.parent / "task.md"
        self.issue.write_text("task")

    def run_git(self, *args, stamp="1700000000"):
        date = f"@{stamp} +0000"
        env = dict(os.environ, GIT_AUTHOR_DATE=date, GIT_COMMITTER_DATE=date)
        return subprocess.check_output(["git", *args], cwd=self.root, env=env, text=True).strip()

    def commit(self, text):
        (self.root / "file").write_text(text)
        self.run_git("add", "file")
        self.run_git("commit", "-qm", text)
        return self.run_git("rev-parse", "HEAD")

    def trial(self):
        return unseen.trial_identity(self.base, self.run_git("rev-parse", "HEAD"),
                                     self.issue, self.issue.read_text())

    def test_move_during_trial_does_not_authorize_another_change(self):
        other = self.commit("other")
        self.run_git("switch", "--detach", self.base)
        self.prepare()
        original = self.commit("original")
        trial = self.trial()
        unseen.spend(self.cases, trial)
        self.run_git("switch", "--detach", other)
        self.cases.write_text("[1]")
        unseen.spend(self.cases, trial)
        marker = self.cases.with_suffix(".spent")
        self.assertFalse(unseen.spent_in_scope(marker, self.issue, self.base))
        self.run_git("switch", "--detach", original)
        self.assertTrue(unseen.spent_in_scope(marker, self.issue, self.base))
        self.issue.write_text("changed")
        unseen.spend(self.cases, trial)
        self.assertFalse(unseen.spent_in_scope(marker, self.issue, self.base))

    def prepare(self):
        start = unseen.preparation_state(self.base)
        unseen.record_preparation(self.cases, self.base, self.issue, start)

    def valid(self):
        return unseen.prepared_before(self.cases, self.base, self.issue)

    def test_same_second_and_wrong_inputs(self):
        os.utime(self.cases, (1700000000.5, 1700000000.5))
        self.prepare()
        self.commit("change")
        self.assertTrue(self.valid())
        self.assertFalse(unseen.prepared_before(self.cases, "wrong", self.issue))
        self.issue.write_text("changed")
        self.assertFalse(self.valid())
        self.issue.write_text("task")
        self.cases.write_text("[1]")
        self.assertFalse(self.valid())

    def test_commit_before_preparation_in_same_second(self):
        self.commit("change")
        os.utime(self.cases, (1700000000.5, 1700000000.5))
        with self.assertRaises(unseen.overfit.NoVerdict):
            self.prepare()

    def test_dirty_and_parallel_change(self):
        start = unseen.preparation_state(self.base)
        (self.root / "file").write_text("dirty")
        with self.assertRaises(unseen.overfit.NoVerdict):
            self.prepare()
        self.commit("change")
        self.run_git("switch", "--detach", self.base)
        with self.assertRaises(unseen.overfit.NoVerdict):
            unseen.record_preparation(self.cases, self.base, self.issue, start)

    def test_old_author_replayed_by_cherry_pick(self):
        (self.root / "file").write_text("older")
        self.run_git("commit", "-qam", "old", stamp="1600000000")
        old = self.run_git("rev-parse", "HEAD")
        self.run_git("switch", "--detach", self.base)
        self.prepare()
        self.run_git("cherry-pick", old)
        self.assertEqual(self.run_git("log", "-1", "--format=%at"), "1600000000")
        self.assertTrue(self.valid())

    def test_unfinished_preparation_is_not_reused(self):
        state = unseen.preparation_state(self.base)
        def reusable():
            return unseen.reusable_preparation(self.cases, self.base, self.issue, state)
        self.assertFalse(reusable())
        self.prepare()
        self.assertTrue(reusable())
        self.cases.with_suffix(".prepared").write_text("{")
        self.assertFalse(reusable())

    def test_amend_after_preparation(self):
        self.prepare()
        self.commit("change")
        self.run_git("commit", "--amend", "-qm", "amended")
        self.assertTrue(self.valid())

    def test_retry_needs_matching_spent_inputs(self):
        self.commit("change")
        marker = self.cases.with_suffix(".spent")
        marker.touch()
        self.assertFalse(unseen.spent_in_scope(marker, self.issue, self.base))
        unseen.spend(self.cases, self.trial())
        self.assertTrue(unseen.spent_in_scope(marker, self.issue, self.base))
        self.assertFalse(unseen.spent_in_scope(marker, self.issue, "other"))
        self.cases.write_text("[2]")
        self.assertFalse(unseen.spent_in_scope(marker, self.issue, self.base))

    def test_previous_run_cannot_admit_an_unprepared_waiting_set(self):
        self.commit("change")
        folder = self.cases.parent
        unseen.spend(self.cases, self.trial())
        self.assertTrue(unseen.ready_for_trial(None, folder, self.issue, self.base))
        late = folder / "late.json"
        late.write_text("[]")
        self.assertFalse(unseen.ready_for_trial(late, folder, self.issue, self.base))

    def test_spent_and_waiting_sets_are_local_to_the_checkout(self):
        self.commit("change")
        other = self.root.parent / "other"
        self.run_git("worktree", "add", "--detach", str(other), self.base)
        unseen.spend(self.cases, self.trial())
        folder = self.cases.parent
        original = unseen.scope(folder, self.issue, self.base, True)
        with patch.object(unseen, "ROOT", other):
            self.assertNotEqual(original, unseen.scope(folder, self.issue, self.base, True))
            self.assertFalse(unseen.ready_for_trial(None, folder, self.issue, self.base))

    def test_provider_failure_preserves_retry_and_changed_task_is_rejected(self):
        self.commit("change")
        retry = self.root / "trial.interrupted"
        retry.write_text("original")
        target = self.cases.parent / retry.name
        with patch.object(unseen.overfit, "select_provider", side_effect=RuntimeError):
            with self.assertRaises(RuntimeError):
                unseen.begin_trial(self.cases, self.trial(), target.parent, retry, "codex",
                                   self.issue, self.issue.read_text())
        self.assertEqual(target.read_text(), self.cases.name)
        self.assertTrue(unseen.spent_in_scope(self.cases.with_suffix(".spent"), self.issue, self.base))
        self.issue.write_text("changed")
        with self.assertRaises(unseen.overfit.NoVerdict):
            unseen.check_task(self.issue, "task")

    def test_spent_does_not_authorize_an_unrelated_change(self):
        old = self.commit("old")
        self.run_git("switch", "--detach", self.base)
        self.prepare()
        self.commit("new")
        self.assertTrue(self.valid())
        unseen.spend(self.cases, self.trial())
        self.commit("follow-up")
        self.assertTrue(unseen.ready_for_trial(None, self.cases.parent, self.issue, self.base))
        self.run_git("switch", "--detach", old)
        self.assertFalse(unseen.ready_for_trial(None, self.cases.parent, self.issue, self.base))

    def test_same_time_writers_do_not_overwrite_spent_inputs(self):
        self.commit("change")
        with patch.object(unseen.time, "time_ns", return_value=123), patch.object(
                unseen, "unseen_situations", side_effect=[["one"], ["two"]]):
            first = unseen.write_set(self.cases.parent, self.issue, True, self.base, "task")
            unseen.spend(first, self.trial())
            second = unseen.write_set(self.cases.parent, self.issue, True, self.base, "task")
        self.assertNotEqual(first, second)
        self.assertTrue(unseen.spent_in_scope(first.with_suffix(".spent"), self.issue, self.base))

    def test_amend_after_trial_can_retry_but_new_series_cannot(self):
        self.prepare()
        self.commit("first")
        self.assertTrue(self.valid())
        unseen.spend(self.cases, self.trial())
        self.run_git("commit", "--amend", "-qm", "amend once")
        self.run_git("commit", "--amend", "-qm", "amend twice")
        self.assertTrue(unseen.ready_for_trial(None, self.cases.parent, self.issue, self.base))
        self.run_git("switch", "--detach", self.base)
        self.commit("different")
        self.assertFalse(unseen.ready_for_trial(None, self.cases.parent, self.issue, self.base))

    def test_replacement_uses_original_task_even_when_interrupted(self):
        original = self.issue.read_text()
        self.cases.write_text('[{"id":"cause-1","say":"demo","expect":{"must":"example"}}]')

        def no_result(*args):
            self.issue.write_text("changed")
            return {"cause-1": None}

        with patch.object(unseen, "right_on", side_effect=no_result), patch.object(
                unseen, "fit_cases", side_effect=RuntimeError) as generate:
            with self.assertRaises(RuntimeError):
                unseen.shown_on(self.cases, original, self.base)
        self.assertEqual(generate.call_args.args[0], "task")

    def test_interrupted_replacement_preserves_crlf_retry(self):
        self.issue.write_bytes(b"first\r\nsecond\r\n")
        self.prepare()
        self.commit("change")
        self.assertTrue(self.valid())
        trial = self.trial()
        unseen.spend(self.cases, trial)
        marker = self.cases.with_suffix(".spent")
        self.assertTrue(unseen.spent_in_scope(marker, self.issue, self.base))

        def interrupted(*args):
            self.cases.write_text("[2]")
            raise KeyboardInterrupt

        with patch.object(unseen, "of_texts_right", side_effect=interrupted):
            with self.assertRaises(KeyboardInterrupt):
                unseen.run_trial(self.cases, trial, False, self.issue.read_text(), self.base, False)
        self.assertTrue(unseen.spent_in_scope(marker, self.issue, self.base))

    def test_task_edit_during_generation_leaves_a_retry_not_a_waiting_set(self):
        self.commit("change")
        trial = self.trial()
        folder = self.cases.parent
        retry = folder / "test.interrupted"

        def generate(text, revision):
            self.issue.write_text("changed")
            return [text]

        with patch.object(unseen, "unseen_situations", side_effect=generate):
            fresh = unseen.write_set(folder, self.issue, True, self.base, "task")
        with self.assertRaises(unseen.overfit.NoVerdict):
            unseen.begin_trial(fresh, trial, folder, retry, "codex", self.issue, "task")
        self.issue.write_text("task")
        self.assertIsNone(unseen.set_of(folder, self.issue, True))
        self.assertEqual(retry.read_text(), fresh.name)
        self.assertTrue(unseen.spent_in_scope(fresh.with_suffix(".spent"), self.issue, self.base))

    def test_superseded_preparation_does_not_return_after_trial(self):
        folder = self.cases.parent
        self.cases = folder / "task.z.scripts.json"
        self.cases.write_text("[]")
        self.prepare()
        self.cases.write_text("changed")
        self.cases = folder / "task.a.scripts.json"
        self.cases.write_text("[1]")
        self.prepare()
        self.assertEqual(unseen.set_of(folder, self.issue, True), self.cases)
        self.commit("first")
        unseen.spend(self.cases, self.trial())
        self.assertIsNone(unseen.set_of(folder, self.issue, True))
        self.assertTrue(unseen.ready_for_trial(None, folder, self.issue, self.base))

    def test_sibling_worktree_only(self):
        other = self.root.parent / "sibling"
        self.run_git("worktree", "add", "--detach", str(other), self.base)
        self.assertEqual(unseen.preparation_root(other), other.resolve())
        with self.assertRaises(unseen.overfit.NoVerdict):
            unseen.preparation_root(self.root.parent)

    def test_checkout_of_existing_change_is_not_preparation(self):
        old = self.commit("old")
        self.run_git("switch", "--detach", self.base)
        self.prepare()
        self.run_git("switch", "--detach", old)
        self.assertFalse(self.valid())


if __name__ == "__main__":
    unittest.main()
