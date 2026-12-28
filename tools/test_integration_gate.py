"""Integration receipts in a disposable repository with offline publication."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class RetryScope(unittest.TestCase):
    def test_unavailable_or_mismatched_comparison_uses_the_checked_tree(self):
        import sys
        from unittest.mock import patch
        with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]):
            import stack

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "stack-gates"
            path = Path(tmp) / "unseen/steps/head"
            path.parent.mkdir(parents=True)
            valid = dict(task="a" * 64, tree="head", base="base")
            for record in (None, "{", "[]", json.dumps(dict(valid, task="x" * 64)),
                           json.dumps(dict(valid, tree="other")), json.dumps(dict(valid, base="other"))):
                if record is not None:
                    path.write_text(record)
                inputs = [False, "base", "head", "report"]
                self.assertEqual(stack.retry_history(folder, "key", inputs, None),
                                 folder / "key.partial/retries")


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        repo = home / "repo"
        tools = repo / "tools"
        tools.mkdir(parents=True)
        self.repo, self.log, self.result = repo, home / "log", home / "result"
        self.result.write_text("first")
        self.env = dict(os.environ, STACK_RETRY_PR="", PATH=str(home) + os.pathsep + os.environ["PATH"],
                        LOG=str(self.log), URL=str(repo), GIT_CONFIG_GLOBAL=os.devnull,
                        CHECKER=str(Path(__file__).resolve().with_name("whole-way.py")))
        for file in ("merge.sh", "stack.py", "preflight.py"):
            shutil.copy2(Path(__file__).with_name(file), tools)
        (tools / "whole-way.py").write_text("""
import os, sys, time
from pathlib import Path
log = Path(os.environ["LOG"])
if os.getenv("TEST_RETRY"):
    hints = Path(sys.argv[sys.argv.index("--retry-history") + 1])
    from concurrent.futures import ThreadPoolExecutor
    import runpy
    completed = runpy.run_path(os.environ["CHECKER"])["completed"]
    failed = os.getenv("TEST_RETRY") == "fail"
    order = []
    def check(name):
        order.append(name)
        return failed and name == "last"
    with ThreadPoolExecutor(max_workers=1) as pool:
        results = dict(completed(pool, ["first", "last"], check, hints, "base checker"))
    assert set(results) == {"first", "last"}
    with log.open("a") as out:
        print(",".join(order), file=out)
    if any(results.values()):
        (hints / "passed").touch()
        sys.exit(1)
    assert not (hints / "passed").exists()
    sys.exit(0)
if os.getenv("EXPECT_INPUT"):
    assert (Path(sys.argv[2]) / "input").read_text() == "a"
with log.open("a") as out:
    print("gate", file=out)
time.sleep(0.2)
sys.exit(int(log.with_suffix(".fail").exists()))
""")
        def script(path, body):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(0o755)
        script(tools / "scripts-key.sh", """
if test -n "$EXPECT_INPUT" && test "$1" != "${1%/change}"; then test -f "$1/input" || exit 1; fi
echo same
""")
        script(repo / "templates/review/lib/standards-issue.sh", 'test ! -f "$LOG.reject" || exit 1; cat "$3" >"$LOG.closed"; echo closed >>"$LOG"')
        script(home / "gh", r"""
case "$*" in
  "repo view --json url"*) echo "$URL";;
  "repo view --json nameWithOwner"*) echo fixture/repo;;
  "pr view 1 --json headRefOid"*) printf '%s\tmain\n' "$HEAD_ID";;
  "pr view 1 --json mergeCommit"*) echo "$HEAD_ID";;
  "api repos/fixture/repo/pulls/1") printf '{"number":1,"head":{"sha":"%s"},"base":{"ref":"main","sha":"%s"},"state":"open","draft":false,"merged":false}' "$HEAD_ID" "$(git rev-parse main)";;
  "api repos/fixture/repo/stacks"*) echo '[]';;
  "pr merge 1 "*) if [ -n "${CHANGE_REPORT:-}" ]; then echo changed >"$CHANGE_REPORT"; fi
                   echo publish >>"$LOG"; test ! -f "$LOG.pause";;
  *) exit 2;;
esac
""")
        script(repo / "templates/review/lib/selftest.sh", "exit 0")
        (tools / "preflight.py").write_text("def early(root): return True\n")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.invalid")
        self.commit("base")
        self.git("checkout", "-qb", "candidate")
        self.propose("a")
        self.git("checkout", "-q", "main")
        self.merge = ("bash", "tools/merge.sh", "1", "1", str(self.result))

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, env=self.env, text=True).strip()

    def commit(self, name):
        self.git("add", ".")
        self.git("commit", "-qm", name)

    def propose(self, value):
        (self.repo / "input").write_text(value)
        self.commit(value)
        self.env["HEAD_ID"] = self.git("rev-parse", "HEAD")
        receipts = self.repo / ".git/unseen"
        receipts.mkdir(exist_ok=True)
        (receipts / self.git("rev-parse", "HEAD^{tree}")).touch()

    def invoke(self, *args, succeeds=True):
        result = subprocess.run(args, cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, succeeds, result.stdout + result.stderr)

    def record_comparison(self, base, head, task):
        folder = self.repo / ".git/unseen"
        name = self.git("rev-parse", head + "^{tree}")
        receipt = f"{task}\nprovider=codex\n"
        for path in (folder, folder / "codex", folder / "steps"):
            path.mkdir(exist_ok=True)
        for path in (folder, folder / "codex"):
            (path / name).write_text(receipt)
        (folder / "steps" / name).write_text(json.dumps(dict(
            base=self.git("rev-parse", base + "^{tree}"), tree=name, receipt=receipt,
            task=hashlib.sha256(task.read_bytes()).hexdigest())))

    def export(self, succeeds=True):
        target = self.repo.parent / "export"
        target.mkdir()
        self.invoke("python3", "-B", "-c",
                    "import sys; sys.path.insert(0, 'tools'); import stack; stack.unpack(*sys.argv[1:])",
                    self.env["HEAD_ID"], str(target), succeeds=succeeds)
        return target

    def test_replaced_commit_uses_original_tree(self):
        head = self.env["HEAD_ID"]
        expected = self.git("rev-parse", head + "^{tree}")
        self.git("replace", head, "main")
        self.assertEqual((self.export() / "input").read_text(), "a")
        self.invoke("python3", "-B", "-c",
                    "import sys; sys.path.insert(0, 'tools'); import stack; "
                    "assert stack.tree(sys.argv[1]) == sys.argv[2]", head, expected)

    def test_export_refuses_link_parent(self):
        target = self.repo.parent / "export"
        target.mkdir()
        (target / "tools").symlink_to(self.repo.parent)
        self.invoke("python3", "-B", "-c",
                    "import sys; sys.path.insert(0, 'tools'); import stack; stack.unpack(*sys.argv[1:])",
                    self.env["HEAD_ID"], str(target), succeeds=False)
        self.assertFalse((self.repo.parent / "stack.py").exists())

    def test_archive_mode_ignores_personal_settings(self):
        self.git("config", "tar.umask", "0100")
        target = self.export()
        self.assertTrue((target / "tools/merge.sh").stat().st_mode & 0o100)

    def test_archive_ignores_personal_tar_options(self):
        tar = self.repo.parent / "tar"
        tar.write_text('#!/bin/sh\ntest -z "$TAR_OPTIONS" || exit 1\n'
                       f'exec "{shutil.which("tar")}" "$@"\n')
        tar.chmod(0o700)
        self.env["TAR_OPTIONS"] = "--exclude=input"
        self.assertEqual((self.export() / "input").read_text(), "a")

    def test_export_preserves_blob_bytes(self):
        expected = (self.repo / "tools/merge.sh").read_bytes()
        self.git("config", "core.autocrlf", "true")
        self.assertEqual((self.export() / "tools/merge.sh").read_bytes(), expected)

    def test_checkout_preserves_blob_bytes(self):
        self.git("config", "core.autocrlf", "true")
        alternate = self.repo.parent / "caller-index"
        self.env["GIT_INDEX_FILE"] = str(alternate)
        self.invoke("python3", "-B", "-c", """
import sys
from pathlib import Path
sys.path.insert(0, 'tools')
import stack
with stack.checkout(Path.cwd().parent, 'trial', sys.argv[1]) as root:
    assert (root / 'tools/merge.sh').read_bytes() == Path('tools/merge.sh').read_bytes()
    assert not stack.output('git', '-C', root, 'status', '--porcelain')
""", self.env["HEAD_ID"])
        self.assertFalse(alternate.exists())

    def test_incomplete_export(self):
        git = self.repo.parent / "git"
        git.write_text('#!/bin/sh\ncase " $* " in *" cat-file "*) exit 0;; esac\n'
                       f'exec "{shutil.which("git")}" "$@"\n')
        git.chmod(0o700)
        self.export(succeeds=False)

    def test_personal_attributes_cannot_drop_inputs(self):
        attributes = self.repo.parent / "attributes"
        attributes.write_text("input export-ignore\n")
        config = self.repo.parent / "config"
        config.write_text(f'[core]\n    attributesFile = "{attributes}"\n')
        (self.repo / ".git/info/attributes").write_text("input export-ignore\n")
        self.env.update(GIT_CONFIG_GLOBAL=str(config), EXPECT_INPUT="1")
        self.invoke(*self.merge)
        self.assertIn("gate", self.log.read_text())

    def test_ordered_landing_reuses_both_steps_after_interruption(self):
        lower = self.env["HEAD_ID"]
        self.git("checkout", "-qb", "upper", lower)
        self.propose("b")
        upper = self.env["HEAD_ID"]
        self.git("checkout", "-q", "main")
        second = self.result.with_name("second")
        second.write_text("second")
        # Task definitions remain fixed when a publication report changes.
        first_task, next_task = self.repo.parent / "task1", self.repo.parent / "task2"
        first_task.write_text("lower task")
        next_task.write_text("upper task")
        self.record_comparison("main", lower, first_task)
        self.record_comparison(lower, upper, next_task)
        remote = self.repo.parent / "remote.git"
        self.git("clone", "-q", "--bare", ".", str(remote))
        self.env["URL"] = str(remote)
        (self.repo.parent / "gh").write_text(r"""#!/bin/sh
set -eu
remote() { git --git-dir="$URL" "$@"; }
case "$*" in
  "repo view --json url"*) echo "$URL"; exit;;
  "repo view --json nameWithOwner"*) echo fixture/repo; exit;;
  "api repos/fixture/repo/stacks"*) echo '[]'; exit;;
  "api "*) n=${2##*/};;
  *) n=$3;;
esac
case "$n" in
  1) branch=candidate;;
  2) branch=upper;;
  *) exit 2;;
esac
head=$(remote rev-parse "$branch")
base=$(remote rev-parse main)
case "$*" in
  *" --json baseRefName "*) echo main;;
  *" --json headRefOid,baseRefName "*) printf '%s\tmain\n' "$head";;
  *" --json headRefOid,headRefName,"*) echo "$head $branch main";;
  *" --json mergeCommit "*) echo "$base";;
  *" --json state,"*) echo '{"state":"MERGED","headRefOid":"'"$head"'","baseRefName":"main","mergeCommit":{"oid":"'"$base"'"}}';;
  *" --json headRefName,"*) echo '{"state":"OPEN","headRefOid":"'"$head"'","headRefName":"'"$branch"'","baseRefName":"main","isDraft":false,"isCrossRepository":false,"statusCheckRollup":[]}';;
  "api "*) echo '{"number":'"$n"',"head":{"sha":"'"$head"'"},"base":{"ref":"main","sha":"'"$base"'"},"state":"open","draft":false,"merged":false}';;
  "pr merge "*)
    echo "publish $n" >>"$LOG"
    if test -f "$LOG.pause"; then
      echo changed >"$CHANGE_REPORT"
      exit 1
    fi
    commit=$(git commit-tree "$head^{tree}" -p "$base" -m squash)
    git push -q "$URL" "$commit:refs/heads/main";;
  *) exit 2;;
esac
""")
        command = ("bash", "tools/merge.sh", "--stack", "1", lower, "1", str(self.result),
                   "2", upper, "2", str(second))
        pause = self.log.with_suffix(".pause")
        pause.touch()
        self.env["CHANGE_REPORT"] = str(second)
        self.invoke(*command, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines(), ["gate", "gate", "publish 1"])
        pause.unlink()
        saved, = (self.repo / ".git").glob("ordered-results-*")
        self.assertEqual(second.read_text().strip(), "changed")
        self.assertEqual((saved / "second.md").read_text(), "second")
        self.invoke(*command[:-1], str(saved / "second.md"))
        self.assertEqual(self.log.read_text().splitlines(),
                         ["gate", "gate", "publish 1", "publish 1", "closed", "publish 2", "closed"])
        self.assertEqual(self.git("--git-dir=" + str(remote), "rev-parse", "main^{tree}"),
                         self.git("rev-parse", upper + "^{tree}"))

    def test_two_early_requests_share_only_a_finished_success(self):
        early = ("bash", "tools/merge.sh", "--check-merge", self.env["HEAD_ID"], str(self.result))
        failure = self.log.with_suffix(".fail")
        failure.touch()
        self.invoke(*early, succeeds=False)
        failure.unlink()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.invoke, *early) for _ in range(2)]
            for job in jobs:
                job.result()
        self.invoke(*self.merge)
        self.assertEqual(self.log.read_text().splitlines(), ["gate", "gate", "publish", "closed"])
        receipt, = [f for f in (self.repo / ".git/stack-gates").iterdir() if not f.suffix]
        receipt.write_bytes(b"partial")
        self.invoke(*early)
        changed = self.repo / "tools/whole-way.py"
        changed.write_text(changed.read_text() + "# revised check")
        self.invoke(*early, succeeds=False)
        self.commit("checker")
        self.invoke(*early)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 4)

    def test_closure_uses_the_checked_report(self):
        self.env["CHANGE_REPORT"] = str(self.result)
        self.invoke(*self.merge)
        self.assertEqual(self.result.read_text().strip(), "changed")
        self.assertEqual(self.log.with_suffix(".closed").read_text(), "first")

    def test_closure_failure_keeps_the_checked_report(self):
        self.log.with_suffix(".reject").touch()
        self.env["CHANGE_REPORT"] = str(self.result)
        self.invoke(*self.merge, succeeds=False)
        saved, = (self.repo / ".git").glob("result-1.*")
        self.assertEqual(saved.read_text(), "first")

    def test_implicit_client_and_expected_base(self):
        self.env.pop("EVAL_PROVIDER", None)
        self.env.pop("CODEX_THREAD_ID", None)
        early = ("bash", "tools/merge.sh", "--check-merge", self.env["HEAD_ID"], str(self.result))
        self.invoke(*early)
        self.env["CODEX_THREAD_ID"] = "one"
        self.invoke(*early)
        self.env["CODEX_THREAD_ID"] = "two"
        self.invoke(*early)
        self.assertEqual(self.log.read_text().splitlines(), ["gate", "gate"])
        self.invoke("python3", "-B", "tools/stack.py", "--gate", *early[-2:],
                    self.env["HEAD_ID"], succeeds=False)

    def test_failed_parent_promotes_a_retry_only_for_its_fix(self):
        task = self.repo.parent / "task"
        task.write_text("original")
        def check(fail=False):
            self.record_comparison("main", self.env["HEAD_ID"], task)
            self.env["TEST_RETRY"] = "fail" if fail else "check"
            self.invoke("python3", "-B", "tools/stack.py", "--gate",
                        self.env["HEAD_ID"], str(self.result), succeeds=not fail)

        check(fail=True)
        self.git("checkout", "-q", "candidate")
        self.propose("other")
        task.write_text("another task")
        self.git("checkout", "-q", "main")
        check()
        self.git("checkout", "-q", "candidate")
        self.propose("fix")
        task.write_text("original")
        self.git("checkout", "-q", "main")
        check()
        self.assertEqual(self.log.read_text().splitlines(), ["first,last", "first,last", "last,first"])

    def test_reused_local_branch_has_no_unrelated_retry(self):
        self.env["TEST_RETRY"] = "fail"
        self.invoke("bash", "tools/merge.sh", "--check-merge",
                    self.env["HEAD_ID"], str(self.result), succeeds=False)
        self.git("branch", "-m", "candidate", "old")
        self.git("checkout", "-qb", "candidate", "main")
        self.propose("other")
        self.git("checkout", "-q", "main")
        self.env["TEST_RETRY"] = "check"
        self.invoke("bash", "tools/merge.sh", "--check-merge", self.env["HEAD_ID"], str(self.result))
        self.assertEqual(self.log.read_text().splitlines(), ["first,last", "first,last"])

    def test_same_branch_direct_child_without_task_identity_starts_fresh(self):
        self.env["TEST_RETRY"] = "fail"
        self.invoke("bash", "tools/merge.sh", "--check-merge",
                    self.env["HEAD_ID"], str(self.result), succeeds=False)
        self.git("checkout", "-q", "candidate")
        self.propose("other")
        self.git("checkout", "-q", "main")
        self.env["TEST_RETRY"] = "check"
        self.invoke("bash", "tools/merge.sh", "--check-merge", self.env["HEAD_ID"], str(self.result))
        self.assertEqual(self.log.read_text().splitlines(), ["first,last", "first,last"])

    def test_pull_number_distinguishes_a_new_step_from_a_correction(self):
        def check(pr, fail=False):
            self.env["TEST_RETRY"] = "fail" if fail else "check"
            self.env["STACK_RETRY_PR"] = pr
            if fail:
                self.invoke("bash", "tools/merge.sh", "--check-merge",
                            self.env["HEAD_ID"], str(self.result), succeeds=False)
            else:
                self.invoke("python3", "-B", "tools/stack.py", "--gate",
                            self.env["HEAD_ID"], str(self.result), self.git("rev-parse", "main"))

        check("1", fail=True)
        self.git("checkout", "-qb", "second", "candidate")
        self.propose("step")
        self.git("checkout", "-q", "main")
        check("2")
        self.git("checkout", "-qb", "renamed", "main")
        self.propose("fix")
        self.git("checkout", "-q", "main")
        check("1")
        self.assertEqual(self.log.read_text().splitlines(), ["first,last", "first,last", "last,first"])

    def test_publication_retry_and_changed_inputs(self):
        pause = self.log.with_suffix(".pause")
        pause.touch()
        self.invoke(*self.merge, succeeds=False)
        pause.unlink()
        self.invoke(*self.merge)
        self.assertEqual(self.log.read_text().splitlines(), ["gate", "publish", "publish", "closed"])
        self.result.write_text("second")
        self.invoke(*self.merge)
        self.git("checkout", "-q", "candidate")
        self.propose("b")
        self.git("checkout", "-q", "main")
        self.invoke(*self.merge)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 3)

if __name__ == "__main__":
    unittest.main()
