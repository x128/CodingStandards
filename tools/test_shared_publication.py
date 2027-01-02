"""Shared results must not give an individual change permission to land."""
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "templates/review/lib"))
import selftest_groups as groups
import selftest_context


class SharedPublication(unittest.TestCase):
    def exercise(self, group, scenario, expected):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            work = root / "work"
            work.mkdir()
            groups.prepare(group, root)
            _, parts = groups.pieces()
            setup, boundary, _ = parts["publish"].partition("\n# part: ")
            self.assertTrue(boundary)
            groups.write_program(root, parts, setup + "\n" + scenario)
            home = root / "home"
            (home / ".claude").mkdir(parents=True)
            env = dict(selftest_context.worker_environment(), HOME=str(home), TMPDIR=str(root),
                       CLAUDE_CONFIG_DIR=str(home / ".claude"), GIT_CONFIG_NOSYSTEM="1")
            result = subprocess.run(["bash", root / "run-group", work], cwd=work, env=env,
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                    text=True, timeout=180)
            self.assertEqual(result.returncode, 0, result.stdout)
            self.assertIn("ok    " + expected + " (exit 3)", result.stdout)
            self.assertEqual((work / "finished").read_text().strip(), "passed")

    def test_gate_cannot_add_work(self):
        self.exercise("publish-push", r"""
published_project origin
set_level push
reviewed_change
cat >.review/gates.sh <<'EOF'
#!/usr/bin/env bash
jq '.regression="after-merge" | .members=[{"task":{"id":"other"}}]' .review/task.json >"$1.task"
mv "$1.task" .review/task.json
echo '{"build":{"status":"pass","blocking":true,"command":"true","output":""}}' >"$1"
EOF
land_run "a gate cannot add a task to reviewed work" 3 "the shared task selection changed"
holds "a changed group creates no branch" not local_has task/T-001
holds "the remote has no new branch" not remote_has task/T-001
""", "a gate cannot add a task to reviewed work")

    def test_stack_result_cannot_approve_single_pr(self):
        self.exercise("publish-levels", r"""
published_project origin
gates_that_record
reviewed_pull_request pr || fail_setup "review individual pull request"
publish "individual check succeeds" 0 "ready to merge: https://example.test/pull/1" --check
cp "$run/e2e.json" "$WORK/individual.json" || fail_setup "keep individual result"
jq '.status="shared" | .shared_build={index:0,numbers:[1,2]}' "$WORK/individual.json" \
  >"$run/e2e.json" || fail_setup "shared result for a bottom PR"
publish "a shared run cannot authorise the bottom PR alone" 3 "the shared run covers the whole stack" --check
mv "$WORK/individual.json" "$run/e2e.json" || fail_setup "restore individual result"
holds "the refusal does not merge" not gh_called "pr merge"
publish "restoring the individual record restores readiness" 0 "ready to merge" --check
""", "a shared run cannot authorise the bottom PR alone")
