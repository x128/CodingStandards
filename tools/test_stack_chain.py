"""Protocol tests with local substitutes for GitHub and the expensive verification."""
from contextlib import contextmanager, ExitStack, nullcontext
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import stack


class MemberReviews(unittest.TestCase):
    def test_empty_summary_cannot_clear_a_request(self):
        history = '[[{"user":{"login":"a"},"state":"CHANGES_REQUESTED"}]]'
        with patch.object(stack, "output", return_value=history):
            with self.assertRaisesRegex(SystemExit, "PR 7: changes requested"):
                stack.check_reviews("7", dict(reviewDecision="", latestReviews=[]))

    def test_comment_cannot_clear_a_reviewers_request_across_pages(self):
        def review(login, state):
            return dict(user=dict(login=login), state=state)

        pages = [[review("a", "CHANGES_REQUESTED")],
                 [review("b", "APPROVED"), review("a", "COMMENTED")]]
        info = dict(reviewDecision="", latestReviews=[dict(state="COMMENTED")])
        with patch.object(stack, "output", return_value=stack.json.dumps(pages)) as read:
            with self.assertRaisesRegex(SystemExit, "PR 7: changes requested"):
                stack.check_reviews("7", info)
            self.assertIn("--paginate", read.call_args.args)
        for state in ("APPROVED", "DISMISSED"):
            history = pages + [[review("a", state)]]
            with patch.object(stack, "output", return_value=stack.json.dumps(history)):
                stack.check_reviews("7", info)

    def test_optional_review_is_not_an_approval_requirement(self):
        with patch.object(stack, "output", return_value="[[]]"):
            stack.check_reviews("7", dict(reviewDecision="", latestReviews=[]))
        with patch.object(stack, "output", return_value='[[{"state":"COMMENTED"}]]'):
            stack.check_reviews("7", dict(reviewDecision="", latestReviews=[dict(state="COMMENTED")]))

    def test_an_unreadable_or_blocking_review_cannot_authorize_landing(self):
        for row in ({}, dict(reviewDecision="", latestReviews=None),
                    dict(reviewDecision="", latestReviews=[{}]),
                    dict(reviewDecision="CHANGES_REQUESTED", latestReviews=[]),
                    dict(reviewDecision="REVIEW_REQUIRED", latestReviews=[]),
                    dict(reviewDecision="APPROVED", latestReviews=[
                        dict(state="CHANGES_REQUESTED"), dict(state="APPROVED")])):
            with self.subTest(row=row), self.assertRaisesRegex(SystemExit, "PR 7:"):
                stack.check_reviews("7", row)


class ModuleCheck(unittest.TestCase):
    def test_test_module_follows_a_library_change_to_the_tip(self):
        import runpy
        root = stack.ROOT
        load = runpy.run_path
        def scripts(file):
            data = load(file)
            if "check_transition" in data:
                data["check_transition"] = lambda *a: None
            return data

        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "tools").mkdir()
            (folder / "tools/integration_gate.py").touch()
            module = "tools/test_example.py"
            (folder / module).write_text("original")
            report = folder / "result.md"
            report.write_text("pass")
            def unpack(head, dest):
                stack.shutil.copytree(folder, dest, dirs_exist_ok=True)
                if head == "base":
                    return
                (dest / module).write_text("updated")
            def paths(*args):
                return module if args[-1] == "first" else "templates/review/lib/worker.sh"
            def driver(path):
                return scripts(str(root / "tools" / Path(path).name))
            with patch.multiple(stack, ROOT=folder, unpack=unpack, output=paths), \
                    patch.object(runpy, "run_path", driver), patch.object(stack, "check_modules") as run:
                # Separate integration runs still carry the module forward.
                self.assertEqual([range(1), range(1, 2)],
                                 stack.integration_ranges("base", ["first", "tip"], [report, report]))
                self.assertEqual([(c.args[0].name, c.args[1]) for c in run.call_args_list],
                                 [("0", {module}), ("1", {module})])

    def test_reports_and_sibling_modules(self):
        import runpy
        root = stack.ROOT
        load = runpy.run_path
        def driver(path):
            checks = load(str(root / "tools" / Path(path).name))
            if "asks_of_user" in checks:
                checks["asks_of_user"] = lambda path: 0
            return checks
        with tempfile.TemporaryDirectory() as work:
            folder = Path(work)
            (folder / "tools").mkdir()
            (folder / "tools/integration_gate.py").touch()
            script = "templates/review/lib/selftest.sh"
            (folder / script).parent.mkdir(parents=True)
            (folder / script).write_text('holds "old" test -s file\n')
            paths = [script, "tools/test_first.py", "tools/test_second.py"]
            for name in paths[1:]:
                (folder / name).write_text("import unittest\nclass Original(unittest.TestCase):\n"
                                           "    def test_base(self): self.assertNotIn('bad', globals())\n")
            reports = [folder / str(i) for i in range(3)]
            for report in reports:
                report.write_text("pass")
            reports[0].write_text("old — renamed to describe the operation")
            replacement = ""
            def unpack(head, dest):
                stack.shutil.copytree(folder, dest, dirs_exist_ok=True)
                if head == "base":
                    return
                (dest / script).write_text(replacement)
                if head >= 1:
                    (dest / paths[1]).write_text("import unittest\nimport test_second\n"
                        "class Check(unittest.TestCase):\n"
                        "    def test_other(self): self.assertFalse(hasattr(test_second, 'bad'))\n")
                if head == 2:
                    (dest / paths[2]).write_text("import unittest\nbad = True\nclass Extra(unittest.TestCase):\n    def test_self(self): pass\n")
            # Each fixture head has distinct contents. Never query the host Git tree.
            with patch.multiple(stack, ROOT=folder, unpack=unpack, tree=lambda head: str(head),
                                output=lambda *a: paths[a[-1]]), \
                    patch.object(runpy, "run_path", driver):
                with self.assertRaisesRegex(SystemExit, "restore missing self-test checks"):
                    stack.integration_ranges("base", [0, 1], reports[:2])
                replacement = 'holds "renamed" test -s file\n'
                self.assertEqual(stack.integration_ranges("base", [0, 1], reports[:2]),
                                 [range(1), range(1, 2)])
                with self.assertRaises(stack.subprocess.CalledProcessError):
                    stack.integration_ranges("base", [0, 1, 2], reports)

    def test_a_failing_middle_module_stops_the_stack(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            path = root / "tools/test_example.py"
            test = "import unittest\nclass A(unittest.TestCase):\n    def test_example(self): self."
            path.write_text(test + "fail()")
            with self.assertRaises(stack.subprocess.CalledProcessError):
                stack.check_modules(root, {"tools/test_example.py"})
            path.write_text(test + "assertTrue(True)")
            stack.check_modules(root, {"tools/test_example.py"})


class IntegrationScope(unittest.TestCase):
    def test_each_member_requires_its_own_report(self):
        for reports in ([], [b"a", b"b"]):
            with self.assertRaises(ValueError):
                stack.batch_identity([(1, "head")], reports)

    def test_batch_does_not_authorize_its_tip_as_a_standalone_change(self):
        with tempfile.TemporaryDirectory() as tmp, ExitStack() as context:
            root = Path(tmp)
            report = root / "report"
            report.write_bytes(b"checked")
            def output(*args):
                return str(root) if "--git-common-dir" in args else ""
            for name, value in dict(ROOT=root, output=output, rev=lambda x: x, tree=lambda x: x,
                                    integration_runtime=lambda: [True, "test"],
                                    checkout=lambda folder, name, revision: nullcontext(Path(stack.__file__).resolve().parents[1]),
                                    checkout_stamp=lambda path: (), unpack=lambda *_: None).items():
                context.enter_context(patch.object(stack, name, value))
            run = context.enter_context(patch.object(stack.subprocess, "run"))
            steps = [("1", "first"), ("2", "tip")]
            def batch(first):
                return stack.batch_identity(steps, [first, report.read_bytes()])
            stack.gate("tip", report, batch=batch(b"original"))
            stack.gate("tip", report, batch=batch(b"original"))
            self.assertEqual(run.call_count, 1)
            stack.gate("tip", report, batch=batch(b"changed"))
            self.assertEqual(run.call_count, 2)
            stack.gate("tip", report)
            self.assertEqual(run.call_count, 3)
            self.assertEqual([c.kwargs["cwd"] == root for c in run.call_args_list], [False, False, True])
            self.assertEqual(len({str(c.args[0][c.args[0].index("--fault-cache")+1])
                                  for c in run.call_args_list}), 3)


    def test_only_the_original_ordered_suffix_can_use_a_tip_result(self):
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp)
            origin = ["base", "root-tree", "repo", "tracker", "branch", "stack"]
            members = [[str(i), str(i+10), f"tree{i}"] for i in range(9)]
            reports = [f"checked {i}".encode() for i in range(9)]
            scope = stack.integration_scope(origin, members, reports, "environment", [range(len(members))])
            key = stack.scope_key(scope)
            def covered(i, *, rows=None, parent=None, base=None, report=None, runtime="environment"):
                expected = "root-tree" if not i else members[i-1][2]
                return stack.covered_step(folder, key, base or origin, parent or expected,
                                          members[i:] if rows is None else rows,
                                          reports[i] if report is None else report, runtime)
            self.assertFalse(covered(0))
            stack.publish_scope(folder, scope)
            self.assertEqual(list(folder.iterdir()), [folder / "chains"])
            for i in range(9):
                self.assertTrue(covered(i))
                self.assertFalse(covered(i, parent="moved"))
                self.assertFalse(covered(i, report=reports[(i+1) % 9]))
                self.assertFalse(covered(i, runtime="different"))
                self.assertFalse(covered(i, base=[*origin[:-1], "other"]))
                for column in range(3):
                    changed = [row.copy() for row in members[i:]]
                    changed[-1][column] = "changed"
                    self.assertFalse(covered(i, rows=changed))
            self.assertFalse(covered(0, rows=members[::-1]))
            self.assertFalse(covered(0, rows=members[:1]))
            self.assertFalse(covered(4, rows=members[4:6] + members[7:]))
            path = folder / "chains" / key
            path.write_text("{}")
            self.assertFalse(covered(0))
            path.write_text("{")
            self.assertFalse(covered(0))


class Launcher(unittest.TestCase):
    def test_supplement_uses_physical_project_path(self):
        from types import SimpleNamespace
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            alias = root / "alias"
            alias.symlink_to(root, target_is_directory=True)
            observed = []

            def run(order, count, parent, cache, env):
                observed.append(parent)
                self.assertEqual(parent, parent.resolve())
                self.assertEqual(parent.parent, root)
                return True

            groups = SimpleNamespace(selftest_context=None, pieces=lambda: (None, {}),
                                     sections=lambda parts: {"devices": ""},
                                     schedule=lambda jobs, cache: list(jobs), run_groups=run)
            with patch.object(tempfile, "tempdir", str(alias)):
                stack.supplement(groups, root, ["devices"], root / "cache", "environment")
            self.assertEqual(len(observed), 1)

    def test_supplement_device_holder_matches_git_root_through_alias(self):
        import subprocess
        from types import SimpleNamespace
        library = Path(__file__).resolve().parents[1] / "templates/review/lib/common.sh"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            alias = root / "alias"
            alias.symlink_to(root, target_is_directory=True)

            def run(order, count, parent, cache, env):
                for name in ("project", "copy"):
                    project = parent / name
                    subprocess.run(["git", "init", "-q", project], check=True, timeout=15)
                    subprocess.run(["bash", "-ec", """
                        . "$1"
                        cd "$(git rev-parse --show-toplevel)"
                        holder=$(jq -n --arg root "$2" '{kind:"agent", root:$root}')
                        hold_is_this_copys_check "$holder"
                        [[ "$(hold_named "$holder")" == *" of $2 since "* ]]
                    """, "holder", library, project], cwd=project, check=True, timeout=15)
                return True

            groups = SimpleNamespace(selftest_context=None, pieces=lambda: (None, {}),
                                     sections=lambda parts: {"devices": ""},
                                     schedule=lambda jobs, cache: list(jobs), run_groups=run)
            with patch.object(tempfile, "tempdir", str(alias)):
                stack.supplement(groups, root, ["devices"], root / "cache", "environment")

    def test_only_inert_changes(self):
        self.assertTrue(stack.same_runner(b"pass", b"pass # note"))
        self.assertFalse(stack.same_runner(b"pass", b"raise SystemExit"))
        self.assertFalse(stack.same_runner(b"pass", b"return"))
        base = b"run\nexit 0\n"
        self.assertEqual(stack.launcher_program(base + b"# note"), base)
        for addition in (b"run", b"# suite: review", b"run\nexit 0\n"):
            self.assertNotEqual(stack.launcher_program(base + addition), base)


    def test_inherited_launchers_keep_their_own_boundaries_and_retry(self):
        roots = ["a", "a", "b", "b", "b", None, None, "a", "a"]
        spans = [range(i, i + 1) for i in range(7)] + [range(7, 9)]
        with patch.object(stack, "launch_identity", side_effect=lambda root: root):
            order = stack.execution_order(roots, spans, -1)
            self.assertEqual([span.start for span in order], [1, 0, 4, 2, 3, 5, 6, 7])
            self.assertEqual(order[-1], range(7, 9))
            retry = stack.execution_order(roots, spans, 3)
            self.assertEqual([span.start for span in retry], [3, 1, 0, 4, 2, 5, 6, 7])


class Resume(unittest.TestCase):
    def test_retry_after_group_directory_was_cleaned(self):
        from unittest.mock import Mock
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            marker = root / "failed"
            marker.write_text("test")
            groups = Mock()
            groups.pieces.return_value = (None, {})
            groups.sections.return_value = {"test": "test"}
            groups.schedule.return_value = ["test"]
            groups.selftest_context = None
            def run(order, count, folder, cache, env):
                (cache / "test.lock").touch()
                return True
            groups.run_groups.side_effect = run
            stack.retry_interrupted(groups, root, root, marker, self.fail, 0)
            self.assertTrue((root / "selftest/groups/test.lock").exists())
            self.assertFalse(marker.exists())

    def test_sibling_cannot_consume_or_clear_another_tips_failure(self):
        from contextlib import nullcontext
        from subprocess import CalledProcessError
        with tempfile.TemporaryDirectory() as work:
            common = Path(work)
            first = ["a"*40, "b"*40]
            other = ["c"*40, "d"*40]
            calls = []

            def output(cmd, *args):
                if "--git-common-dir" in args:
                    return work
                return Path(args[1]).name if "write-tree" in args else ""

            def run(command, cwd, **kwargs):
                if Path(command[0]).name == "selftest.sh":
                    calls.append(cwd.name)
                    if len(calls) == 1:
                        raise CalledProcessError(1, command)

            with patch.multiple(stack, output=output, tree=str, rev=str,
                                checkout=lambda folder, name, head: nullcontext(common / head),
                                early=lambda *_: True, check_successors=lambda *_: None,
                                source_checks=lambda *_: None, check_revised_rules=lambda *_: None,
                                check_ranges=lambda roots: [range(len(roots))],
                                has_full_pass=lambda *_: bool(calls),
                                stack_groups=lambda *a, **kw: True), patch.object(stack.subprocess, "run", run):
                with self.assertRaises(CalledProcessError):
                    stack.verify("0"*40, first, False)
                stack.verify("0"*40, other, False)
                self.assertEqual(calls, [first[-1]])
                stack.verify("0"*40, first, False)
                self.assertEqual(calls, [first[-1], first[-1]])


class Inventory(unittest.TestCase):
    def test_inventory_matches_private_worker_copies(self):
        groups = stack.group_runner([stack.ROOT])
        with patch.object(groups, "prepare", wraps=groups.prepare) as prepare:
            keys = stack.inventory(groups, stack.ROOT, "fixture")
            self.assertEqual(prepare.call_count, len(groups.GROUPS))
        expected = {}
        with tempfile.TemporaryDirectory() as work:
            for name in groups.sections(groups.pieces()[1]):
                worker = Path(work) / name
                launcher = groups.prepare(name, worker)
                expected[name] = groups.fingerprint(worker, launcher, "fixture")
        self.assertEqual(keys, expected)


    def test_warm_launcher_dispatches_only_missing_or_uncertain_groups(self):
        import fcntl
        groups = stack.group_runner([stack.ROOT])
        with tempfile.TemporaryDirectory() as work:
            cache = Path(work)
            keys = {"one": "a", "two": "b", "three": "c"}
            order = ["three", "two", "one"]
            with patch.object(groups, "inventory", return_value=keys) as read:
                def remaining():
                    return groups.outstanding(order, cache, "env")
                self.assertEqual(remaining(), order)
                (cache / "one.seconds").write_text("1")
                (cache / "one-a.lock").touch()
                self.assertEqual(remaining(), order)
                read.assert_not_called()
                for name, key in keys.items():
                    (cache / (name + "-" + key)).write_text(key)
                self.assertEqual(remaining(), [])
                (cache / "one-a").write_text("wrong")
                (cache / "three-c").unlink()
                self.assertEqual(remaining(), ["three", "one"])
                (cache / "three-c").symlink_to(cache / "one-a")
                (cache / "one-a").write_text("c")
                self.assertEqual(remaining(), ["three", "one"])
                with (cache / "two-b.lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    self.assertEqual(remaining(), order)
                for error in (ValueError("unreadable group"), TypeError("null input")):
                    read.side_effect = error
                    self.assertEqual(remaining(), order)

    def test_no_inventory_on_an_ordinary_run(self):
        import os
        import sys
        groups = stack.group_runner([stack.ROOT])
        with tempfile.TemporaryDirectory() as work, ExitStack() as context:
            context.enter_context(patch.dict(os.environ, SELFTEST_COPY=str(groups.ROOT),
                                             SELFTEST_PASS="", SELFTEST_STACK=""))
            workers = Path(work, "tools/check_workers.py")
            workers.parent.mkdir()
            workers.write_bytes((groups.ROOT / "tools/check_workers.py").read_bytes())
            context.enter_context(patch.object(groups, "ROOT", Path(work)))
            os.environ["SELFTEST_COPY"] = work
            context.enter_context(patch.object(sys, "argv", ["test", work]))
            context.enter_context(patch.object(groups.signal, "signal"))
            context.enter_context(patch.object(groups, "pieces", return_value=("", {"fixtures": ""})))
            context.enter_context(patch.object(groups, "sections", return_value={"a": "", "b": ""}))
            context.enter_context(patch.object(groups, "schedule", return_value=["a", "b"]))
            preview = context.enter_context(patch.object(groups, "outstanding", return_value=[]))
            pool = context.enter_context(patch.object(groups, "run_groups", return_value=True))
            def finish(order, *args, **kwargs):
                kwargs.get("completed", set()).update(order)
                return True
            pool.side_effect = finish
            self.assertEqual(groups.main(), 0)
            preview.assert_not_called()
            self.assertEqual(list(pool.call_args.args[0]), ["a", "b"])
            os.environ["SELFTEST_STACK"] = "1"
            target = Path(work, "evidence")
            os.environ["SELFTEST_PASS"] = str(target)
            # A planner losing an arbitrary subset cannot publish a pass.
            preview.return_value = ["b"]
            self.assertNotEqual(groups.main(), 0)
            self.assertFalse(target.exists())
            preview.return_value = []
            self.assertNotEqual(groups.main(), 0)
            self.assertFalse(target.exists())
            preview.side_effect = lambda order, *a, **k: k["completed"].update(order) or []
            self.assertEqual(groups.main(), 0)
            self.assertTrue(target.exists())
            self.assertEqual(pool.call_count, 2)

    def test_inventory_stops_before_another_copy(self):
        groups = stack.group_runner([stack.ROOT])
        with patch.object(groups, "STOP") as stop, patch.object(groups, "prepare") as prepare:
            stop.is_set.return_value = True
            with self.assertRaises(InterruptedError):
                groups.inventory("test")
            prepare.assert_not_called()


class SourceEvidence(unittest.TestCase):
    def test_changed_checker_rechecks_sources_after_partial_merge(self):
        with tempfile.TemporaryDirectory() as work:
            common = Path(work)
            roots = [common / name for name in ("lower", "middle", "tip")]
            with patch.multiple(stack, changed_source_check=lambda root: True,
                                output=lambda *args: "tools/stack.py"), \
                    patch.object(stack, "check_revised_rules") as check:
                def admit():
                    stack.source_checks(roots, common, False, ["a", "b", "c"],
                                        origin="old", base="new")
                admit()
                self.assertEqual([item.args[0] for item in check.call_args_list], roots[:-1])
                check.side_effect = SystemExit("invalid document")
                with self.assertRaisesRegex(SystemExit, "invalid document"):
                    admit()
                self.assertFalse(list(common.iterdir()))


    def test_same_scripts_cannot_authorize_changed_documentation(self):
        with tempfile.TemporaryDirectory() as work:
            common = Path(work)
            roots = [common / "lower", common / "tip"]
            with patch.multiple(stack, changed_source_check=lambda root: True,
                                check_revised_rules=lambda root: None, tree=lambda rev: rev,
                                output=lambda *args: "context-" + str(args[-1]),
                                has_full_pass=lambda *_: True):
                stack.source_checks(roots, common, True, ["first", "tip"])
                stack.source_checks(roots, common, False, ["first", "tip"])
                with self.assertRaisesRegex(SystemExit, "Missing stack source check"):
                    stack.source_checks(roots, common, False, ["edited", "tip"])


class Chain(unittest.TestCase):
    def setUp(self):
        scope = ExitStack()
        self.addCleanup(scope.close)
        self.root = Path(scope.enter_context(tempfile.TemporaryDirectory()))
        self.base = "initial"
        self.interrupt_at = "2"
        self.calls = []
        self.ready = True
        self.args = []
        for n in "123":
            path = self.root / (n+".md")
            path.write_text("result " + n)
            self.args.extend([n, "head" + n, "1" + n, str(path)])
        scope.enter_context(patch.object(stack, "ROOT", self.root))
        for name, value in dict(output=self.output, rev=lambda _: "initial", tip=lambda *_: self.base,
                                native_stack=lambda *_: 44, native_members=self.members,
                                verify=self.verify, gate=self.check_gate, checkout=self.checkout,
                                unpack=lambda head, folder: self.assertEqual(head, "initial"),
                                land=self.land, close_late=self.close, confirmed_squash=self.confirm,
                                tree=lambda h: h[-1], retargeted=lambda *a: "updated" + a[1],
                                chain_receipts=lambda *_: None).items():
            scope.enter_context(patch.object(stack, name, value))
        scope.enter_context(patch.object(stack.subprocess, "run"))

    def check_gate(self, head, result, base, *, pull_number, batch=None):
        if batch is not None:
            self.assertRegex(batch, r"^[0-9a-f]{64}$")
        self.assertEqual(head, "head" + pull_number)

    def output(self, *args):
        return {"rev-parse": ".", "symbolic-ref": "main", "status": "",
                "config": "tracker", "repo": "repo", "pr": "main"}[args[1]]

    @contextmanager
    def checkout(self, *args):
        yield self.root

    def members(self, repo, url, stack_id, branch, base, steps, previous):
        if not self.ready and base == "merged1":
            raise SystemExit("middle changed")
        return [["name"+p, True, h if base == "initial" else "updated"+p]
                for p, h, _, _ in steps]

    def verify(self, base, heads, land):
        self.assertEqual(heads, ["head1", "head2", "head3"])
        self.calls.append("verify")

    def confirm(self, url, branch, n, parent, head, current):
        self.assertEqual(current, "merged"+n)
        self.assertEqual(head, ("head" if n == "1" else "updated")+n)
        self.assertEqual(parent, "initial" if n == "1" else "merged"+str(int(n)-1))
        return current

    def land(self, root, parent, head, branch, name, step, upper, chain):
        n, issue, report = step
        self.assertEqual(parent, self.base)
        self.assertEqual(report.read_text(), "result " + n)
        self.assertEqual(upper, {"1":"head2,head3", "2":"updated3", "3":""}[n])
        self.base = "merged"+n
        self.calls.append("land"+n)
        if self.interrupt_at == n:
            raise SystemExit("interrupted")

    def close(self, merged, tracker, issue, report):
        self.assertEqual(issue, "1"+merged[-1])
        self.assertEqual(report.read_text(), "result "+merged[-1])
        self.calls.append("close"+merged[-1])

    def test_pair_resumes_after_first_squash_without_a_second_gate(self):
        def merge(root, parent, head, branch, name, step, upper, chain):
            self.base = "merged" + step[0]
            self.calls.append(step[0])
            if step[0] == "1":
                raise KeyboardInterrupt

        with patch.object(stack, "land", merge), patch.object(stack, "verify") as verify, \
                patch.object(stack, "integration_ranges", return_value=[range(2)]), \
                patch.object(stack, "integration_runtime", return_value=[]), \
                patch.object(stack, "gate") as gate:
            with self.assertRaises(KeyboardInterrupt):
                stack.main("--stack", *self.args[:8])
            with patch.object(stack, "native_stack", return_value=None):
                stack.main("--stack", *self.args[:8])
            verify.assert_called_once()
            gate.assert_called_once()
            self.assertEqual(gate.call_args.args[0], "head2")
            self.assertEqual(gate.call_args.kwargs["pull_number"], "2")
            self.assertEqual(self.calls, ["1", "close1", "2", "close2"])

    def test_plain_pair_and_prior_submissions_keep_their_own_protocol(self):
        args = self.args[:8]
        with patch.object(stack, "ordinary_pair") as pair:
            with patch.object(stack, "native_stack", return_value=None):
                stack.main("--stack", *args)
            stack.pair_record(self.root / "stack-continuations", "repo", "main", *args).touch()
            stack.main("--stack", *args)
            self.assertEqual(pair.call_count, 2)

    def test_link_plain_chain_only_after_checks_and_recover_missing_reply(self):
        self.interrupt_at = None
        created = []
        def link(numbers, **kwargs):
            self.assertEqual(self.calls, ["verify"])
            self.assertEqual(numbers, ["1", "2", "3"])
            created.append(44)
            raise OSError("lost response")
        with patch.object(stack, "native_stack", lambda *_: created[0] if created else None), \
                patch.object(stack, "link", link):
            with self.assertRaisesRegex(OSError, "lost response"):
                stack.main("--stack", *self.args)
            Path(self.args[3]).unlink()
            stack.main("--stack", *self.args)
        self.assertEqual(created, [44])
        self.assertEqual(self.calls, ["verify", "verify", "land1", "close1",
                                      "land2", "close2", "land3", "close3"])

    def test_plain_chain_failed_check_creates_no_stack(self):
        with patch.object(stack, "native_stack", return_value=None), \
                patch.object(stack, "gate", side_effect=SystemExit("failed gate")), \
                patch.object(stack, "link") as link:
            with self.assertRaisesRegex(SystemExit, "failed gate"):
                stack.main("--stack", *self.args)
            link.assert_not_called()
        self.assertEqual(self.calls, ["verify"])

    def test_resume_after_each_merge(self):
        for n in "123":
            self.interrupt_at = n
            with self.assertRaisesRegex(SystemExit, "interrupted"):
                stack.main("--stack", *self.args)
        stack.main("--stack", *self.args)
        stack.main("--stack", *self.args)
        self.assertEqual(self.calls, ["verify", "land1", "close1", "land2", "close2", "land3", "close3"])

    def test_interruption_copying_reports_and_cleanup_after_completion(self):
        write = Path.write_bytes
        def interrupted(path, data):
            if path.name == "1.part":
                raise KeyboardInterrupt
            return write(path, data)
        self.interrupt_at = None
        with patch.object(Path, "write_bytes", interrupted), self.assertRaises(KeyboardInterrupt):
            stack.main("--stack", *self.args)
        for name in self.args[3::4]:
            Path(name).unlink()
        stack.main("--stack", *self.args)
        stack.main("--stack", *self.args)
        self.assertEqual(self.calls, ["verify", "land1", "close1", "land2", "close2", "land3", "close3"])
        for pattern in ("*.md", "preparing.json"):
            self.assertFalse(list(self.root.glob("stack-continuations/*/" + pattern)))

    def test_corrected_report_survives_interrupted_replacement(self):
        first = Path(self.args[3])
        first.write_text("obsolete")
        with patch.object(stack, "verify", side_effect=SystemExit("reject")), self.assertRaises(SystemExit):
            stack.main("--stack", *self.args)
        first.write_text("result 1")
        with patch.object(Path, "write_bytes", side_effect=KeyboardInterrupt), self.assertRaises(KeyboardInterrupt):
            stack.main("--stack", *self.args)
        first.unlink()
        self.interrupt_at = None
        stack.main("--stack", *self.args)
        self.assertIn("close3", self.calls)

    def test_expired_reports_during_verification_do_not_skip_verification(self):
        self.interrupt_at = None
        with patch.object(stack, "verify", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                stack.main("--stack", *self.args)
        self.assertEqual(self.calls, [])
        for name in self.args[3::4]:
            Path(name).unlink()
        stack.main("--stack", *self.args)
        self.assertEqual(self.calls, ["verify", "land1", "close1", "land2", "close2", "land3", "close3"])

    def test_recovery_before_verification_refuses_changed_inputs(self):
        with patch.object(stack, "verify", side_effect=KeyboardInterrupt):
            with self.assertRaises(KeyboardInterrupt):
                stack.main("--stack", *self.args)
        Path(self.args[3]).unlink()
        with patch.object(stack, "native_stack", return_value=45):
            with self.assertRaisesRegex(SystemExit, "Stack changed"):
                stack.main("--stack", *self.args)
        saved, = self.root.glob("stack-continuations/*/0.md")
        saved.write_text("changed")
        with self.assertRaisesRegex(SystemExit, "Reports changed"):
            stack.main("--stack", *self.args)
        self.assertEqual(self.calls, [])

    def test_recover_after_temporary_reports_expire(self):
        with self.assertRaisesRegex(SystemExit, "interrupted"):
            stack.main("--stack", *self.args)
        for name in self.args[3::4]:
            Path(name).unlink()
        stack.main("--stack", *self.args)
        self.assertEqual(self.calls, ["verify", "land1", "close1", "land2", "close2", "land3", "close3"])

    def test_expired_input_cannot_hide_a_changed_snapshot(self):
        with self.assertRaisesRegex(SystemExit, "interrupted"):
            stack.main("--stack", *self.args)
        Path(self.args[7]).unlink()
        saved, = self.root.glob("stack-continuations/*/1.md")
        saved.write_text("changed")
        with self.assertRaisesRegex(SystemExit, "Reports changed"):
            stack.main("--stack", *self.args)
        self.assertNotIn("close2", self.calls)

    def test_changed_middle_blocks_the_tail(self):
        self.ready = False
        with self.assertRaisesRegex(SystemExit, "middle changed"):
            stack.main("--stack", *self.args)
        self.assertEqual(self.calls, ["verify", "land1", "close1"])

    def test_changed_report_stops_retry(self):
        with self.assertRaisesRegex(SystemExit, "interrupted"):
            stack.main("--stack", *self.args)
        Path(self.args[7]).write_text("replacement")
        with self.assertRaisesRegex(SystemExit, "Reports changed"):
            stack.main("--stack", *self.args)
        self.assertEqual(self.calls, ["verify", "land1", "close1", "land2"])

    def test_recover_after_local_fast_forward(self):
        with self.assertRaisesRegex(SystemExit, "interrupted"):
            stack.main("--stack", *self.args)
        with patch.object(stack, "rev", return_value="merged2"):
            stack.main("--stack", *self.args)
        self.assertEqual(self.calls, ["verify", "land1", "close1", "land2", "close2", "land3", "close3"])

    def test_report_changed_during_first_merge(self):
        def changed(*args):
            self.land(*args)
            Path(self.args[7]).write_text("replacement")
        with patch.object(stack, "land", changed), self.assertRaisesRegex(SystemExit, "Reports changed"):
            stack.main("--stack", *self.args)
        self.assertNotIn("land2", self.calls)

    def test_cannot_rewrite_before_first_merge(self):
        def moved(*args):
            rows = self.members(*args)
            if args[-1][0]:
                rows[1][2] = "amended2"
            return rows
        with patch.object(stack, "native_members", moved), self.assertRaisesRegex(SystemExit, "Original revision"):
            stack.main("--stack", *self.args)
        self.assertEqual(self.calls, ["verify"])


class Link(unittest.TestCase):
    def test_changed_heads_parents_and_partial_membership_never_post(self):
        import json
        members = [[f"b{i}", True, f"head{i}"] for i in range(1, 4)]
        checked = ("fixture/repo", "b0", "head0", members)
        for change in ("head", "parent", "partial", "draft", "fork"):
            with self.subTest(change=change):
                def pr(i):
                    return dict(number=i, state="open", draft=change == "draft" and i == 2,
                                head=dict(ref=f"b{i}", sha="new" if change=="head" and i==2 else f"head{i}",
                                          repo=dict(full_name="other/repo" if change=="fork" else "fixture/repo")),
                                base=dict(ref=f"b{i-1}", sha="new" if change=="parent" and i==2 else f"head{i-1}"))
                def output(*args):
                    self.assertNotIn("POST", args)
                    if args[1]=="repo":
                        return "fixture/repo"
                    path = args[2]
                    if "pulls/" in path:
                        return json.dumps(pr(int(path.split("/")[-1])))
                    if "stacks?" in path:
                        return '[{"number":7,"open":true}]' if change=="partial" else "[]"
                    return json.dumps(dict(open=True, pull_requests=[pr(1),pr(2)]))
                with patch.object(stack, "output", output), self.assertRaises(SystemExit):
                    stack.link(["1","2","3"], checked=checked)


class Admission(unittest.TestCase):
    def test_each_segment_tip_and_isolated_step_need_their_own_pass(self):
        import os
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            proofs = root / "selftest"
            proofs.mkdir()
            names = ["intermediate-0", "intermediate-1", "upper"]
            for name in names:
                (proofs / name).write_text("passed " + name + "\n")
            def output(cmd, *args):
                if cmd == "git":
                    return "." if args[0] == "rev-parse" else args[1]
                if isinstance(args[-1], Path):
                    return args[-1].name
                return "passed " + args[-1]
            def runner(roots):
                return None if any(r.name == "intermediate-1" for r in roots) else True
            with patch.dict(os.environ, STACK_BASE="base", STACK_HEAD="lower"), \
                    patch.multiple(stack, ROOT=root, output=output, chain_receipts=lambda *_: None,
                                   rev=lambda x: "base" if x == "HEAD" else x.split("^")[0],
                                   unpack=lambda *_: None, group_runner=runner,
                                   changed_source_check=lambda root: False,
                                   stack_groups=lambda *a, **k: True), \
                    patch.object(stack.subprocess, "run"):
                for i, name in enumerate(names):
                    with self.subTest(name=name):
                        (proofs / name).write_text("wrong")
                        trial = root / str(i)
                        trial.mkdir()
                        with self.assertRaisesRegex(SystemExit, "Missing individual"):
                            stack.check_lower("base", "lower", "b,c,d,e", trial)
                        (proofs / name).write_text("passed " + name + "\n")
                stack.check_lower("base", "lower", "b,c,d,e", root)

    def test_incompatible_chain_can_repair_a_broken_base_only_with_its_own_pass(self):
        import subprocess
        import os
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "selftest").mkdir()
            (root / "selftest" / "top").write_text("passed top\n")
            def output(cmd, *args):
                if cmd == "git":
                    return "." if args[0] == "rev-parse" else "lower"
                if args[-1] == root / "base":
                    raise subprocess.CalledProcessError(1, ["scripts-key.sh"])
                if args[-1] == root / "change":
                    return "fixed"
                if args[-1] == root / "upper":
                    return "top"
                return "passed " + args[-1]
            with patch.dict(os.environ, STACK_BASE="base", STACK_HEAD="lower"), \
                    patch.multiple(stack, ROOT=root, output=output, chain_receipts=lambda *_: None,
                                   rev=lambda x: "base" if x == "HEAD" else "top",
                                   unpack=lambda *_: None, changed_source_check=lambda root: False,
                                   stack_groups=lambda *a, **k: False), \
                    patch.object(stack.subprocess, "run"):
                proof = root / "selftest" / "fixed"
                proof.write_text("stale")
                with self.assertRaisesRegex(SystemExit, "Missing individual"):
                    stack.check_lower("base", "lower", "top", root)
                (root / "upper").rmdir()
                proof.write_text("passed fixed")
                with self.assertRaisesRegex(SystemExit, "Missing individual"):
                    stack.check_lower("base", "lower", "top", root)
                (root / "upper").rmdir()
                proof.write_text("passed fixed\n")
                stack.check_lower("base", "lower", "top", root)


class Submission(unittest.TestCase):
    def test_refuse_lost_stack_changed_successor_or_changed_tracker(self):
        import json
        import os
        first = dict(number=1, head=dict(sha="a", ref="one", repo=dict(full_name="r")),
                     base=dict(ref="main", sha="base"), state="open", merged=False, draft=False)
        second = dict(number=2, head=dict(sha="different", ref="two"),
                      base=dict(ref="one", sha="a"), state="open")
        expected = dict(tracker="tracker", id=7, steps=[["1", "a"], ["2", "b"]])
        def output(command, *args):
            if command == "git":
                return tracker
            if args[1].endswith("stacks/7"):
                return json.dumps(dict(open=True, base=dict(ref="main"), pull_requests=[first, second]))
            return json.dumps(first)
        for actual, tracker, why in ((None, "tracker", "stack changed"), (9, "tracker", "stack changed"),
                                     (7, "other", "tracker changed"), (7, "tracker", "chain changed")):
            with self.subTest(why=why), tempfile.TemporaryDirectory() as work, \
                    patch.dict(os.environ, STACK_CHAIN=json.dumps(expected)), \
                    patch.object(stack, "native_stack", return_value=actual), \
                    patch.object(stack, "output", output), patch.object(stack.subprocess, "run") as send:
                with self.assertRaisesRegex(SystemExit, why):
                    stack.submit("1", "a", "base", "r", "main", Path(work)/"record")
                send.assert_not_called()

    def test_interruption_before_request_id_rechecks_the_exact_native_stack(self):
        import json
        import os
        import subprocess
        expected = dict(tracker="tracker", id=7, steps=[["1", "a"]])
        for mode in ("unsent", "pending", "moved", "gone", "merged"):
            row = dict(number=1, head=dict(sha="a", ref="one", repo=dict(full_name="r")),
                       base=dict(ref="main", sha="base"), state="open", merged=mode=="merged", draft=False)
            def output(command, *args):
                if command == "git":
                    return "tracker"
                if args[1].endswith("stacks/7"):
                    return json.dumps(dict(open=True, base=dict(ref="main"), pull_requests=[row]))
                if args[1].endswith("merge-async/abc"):
                    row["merged"] = True
                    return '{"status":"merged"}'
                return json.dumps(row)
            def send(args, **kw):
                self.assertEqual(args[1:3], ["api", "repos/r/pulls/1/merge-async"])
                self.assertIn("sha=a", args)
                if mode == "pending":
                    details = dict(uuid="abc", expected_head_sha="a", merge_method="squash",
                                   merge_action="default", bypass_rules=False)
                    return subprocess.CompletedProcess(args, 1, json.dumps(dict(status="pending", details=details)),
                                                       "gh: error (HTTP 409)")
                row["merged"] = True
                return subprocess.CompletedProcess(args, 0, '{"status":"merged"}')
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as work, \
                    patch.dict(os.environ, STACK_CHAIN=json.dumps(expected)), \
                    patch.object(stack, "native_stack", return_value=None if mode=="gone" else 7), \
                    patch.object(stack, "output", output), patch.object(stack.time, "sleep"), \
                    patch.object(stack.subprocess, "run", side_effect=send) as submit:
                marker = Path(work)/"record"
                if mode == "unsent":
                    with patch.object(stack.subprocess, "run", side_effect=KeyboardInterrupt), \
                            self.assertRaises(KeyboardInterrupt):
                        stack.submit("1", "a", "base", "r", "main", marker)
                    self.assertEqual(marker.read_text(), "a\nbase\nmain\n")
                else:
                    marker.write_text("a\nbase\nmain\n" if mode!="moved" else "a\nother\nmain\n")
                if mode in ("moved", "gone"):
                    with self.assertRaises(SystemExit):
                        stack.submit("1", "a", "base", "r", "main", marker)
                else:
                    stack.submit("1", "a", "base", "r", "main", marker)
                    stack.submit("1", "a", "base", "r", "main", marker)
                    self.assertTrue(row["merged"])
                self.assertEqual(submit.call_count, int(mode in ("unsent", "pending")))

    def test_concurrent_marker_is_never_replaced_by_a_new_submission(self):
        import json
        import os
        row = dict(number=1, head=dict(sha="a", ref="one", repo=dict(full_name="r")),
                   base=dict(ref="main", sha="base"), state="open", merged=False, draft=False)
        def output(command, *args):
            if command == "git":
                return "tracker"
            if args[1].endswith("stacks/7"):
                record.write_text("a\nbase\nmain\nother-ticket\n")
                return json.dumps(dict(open=True, base=dict(ref="main"), pull_requests=[row]))
            return json.dumps(row)
        for expected in (None, dict(id=7, tracker="tracker", steps=[["1", "a"]])):
            with self.subTest(expected=expected), tempfile.TemporaryDirectory() as work, \
                    patch.dict(os.environ, STACK_CHAIN=json.dumps(expected)), \
                    patch.object(stack, "native_stack", return_value=7), \
                    patch.object(stack, "output", output), patch.object(stack.subprocess, "run") as send:
                record = Path(work)/"record"
                with self.assertRaises(FileExistsError):
                    stack.submit("1", "a", "base", "r", "main", record)
                self.assertEqual(record.read_text(), "a\nbase\nmain\nother-ticket\n")
                send.assert_not_called()


class AutomaticPath(unittest.TestCase):
    def test_bad_repository_response_stops_before_selftest(self):
        with patch.object(stack, "output", return_value="example/project"), \
                patch.object(stack, "verify") as verify:
            with self.assertRaisesRegex(SystemExit, r"selftest\.sh.*--check-pr 2"):
                stack.check_pr("a" * 40, 2)
            verify.assert_not_called()

    @staticmethod
    def pr(number, parent, branch):
        return dict(number=number, headRefOid=f"{number:040x}", baseRefName=parent,
                    headRefName=branch, isCrossRepository=False)

    def setUp(self):
        self.rows = [self.pr(1, "main", "a"), self.pr(2, "a", "b"), self.pr(3, "b", "c")]

    def test_middle_uses_complete_chain_in_any_order(self):
        self.assertEqual(stack.select_chain(self.rows[::-1], 2, "main"), self.rows)

    def test_unrelated_branch_and_fork(self):
        rows = self.rows + [self.pr(4, "a", "d"), self.pr(5, "main", "e")]
        self.assertEqual(stack.select_chain(rows, 5, "main"), rows[-1:])
        self.assertEqual(stack.select_chain(rows, 1, "main"), rows[:1])
        self.assertEqual(stack.select_chain(rows, 4, "main"), [rows[0], rows[3]])

    def test_missing_parent_duplicate_and_cycle_fail_closed(self):
        for rows in [self.rows[1:], self.rows * 2, self.rows + [self.pr(4, "c", "main2"),
                     self.pr(5, "main2", "main3")]]:
            if len(rows) == 5:
                rows[0] = self.pr(1, "main3", "a")
            with self.assertRaises(SystemExit):
                stack.select_chain(rows, 2, "main")

    def test_one_shared_verification_and_no_second_launch(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(stack, "rev", return_value="base"), \
                patch.object(stack, "output", return_value=tmp), \
                patch.object(stack, "open_chain", return_value=self.rows), \
                patch.object(stack, "verify") as verify:
            def concurrent(*args, **kwargs):
                with self.assertRaisesRegex(SystemExit, "in progress"):
                    stack.check_pr("base", 2)
            verify.side_effect = concurrent
            stack.check_pr("base", 2)
            verify.assert_called_once_with("base", [r["headRefOid"] for r in self.rows], False, required=2)

    def test_stale_selection_and_changed_graph_cannot_land(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(stack, "rev", return_value="base"), \
                patch.object(stack, "output", return_value=tmp), patch.object(stack, "verify") as verify, \
                patch.object(stack, "open_chain", side_effect=[self.rows, self.rows, self.rows[:2]]):
            with self.assertRaisesRegex(SystemExit, "moved"):
                stack.check_pr("base", 2, "stale")
            verify.assert_not_called()
            with self.assertRaisesRegex(SystemExit, "changed"):
                stack.check_pr("base", 2)

    def test_predecessor_refusal_only_trims_optional_tail(self):
        from contextlib import nullcontext
        from subprocess import CalledProcessError
        from unittest.mock import Mock
        heads = ["a"*40, "b"*40, "c"*40]

        def transition(pair):
            if pair[-1].name == heads[-1]:
                raise CalledProcessError(1, ["preflight"])

        with tempfile.TemporaryDirectory() as work:
            for needed in (2, 3):
                ranges = Mock(return_value=[])
                with patch.multiple(stack, output=lambda *args: work, tree=str, rev=str,
                                    checkout=lambda folder, name, head: nullcontext(Path(work)/head),
                                    early=lambda root: True, check_successors=transition,
                                    source_checks=lambda *args: None, check_ranges=ranges), \
                        patch.object(stack.subprocess, "run"):
                    if needed == 3:
                        with self.assertRaises(CalledProcessError):
                            stack.verify("0"*40, heads, False, required=needed)
                        ranges.assert_not_called()
                    else:
                        stack.verify("0"*40, heads, False, required=needed)
                        ranges.assert_called_once_with([Path(work)/h for h in heads[:2]])
