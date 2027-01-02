"""Local checks for command selection, separate from the full integration suite."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import unittest


from test_integration_gate import IntegrationFixture


class ProjectCommands(IntegrationFixture):
    def test_command_changes_with_tests_share_until_a_worker_repeats(self):
        self.check_worker_batches(add_command=False)

    def test_new_command_with_existing_script_and_tests_keeps_independent_workers(self):
        self.check_worker_batches(add_command=True)

    def test_new_part_shares_with_an_independent_worker_only(self):
        self.check_worker_batches(add_command=False, new_part=True)

    def test_worker_before_a_project_change_keeps_its_own_report(self):
        import stack
        from unittest.mock import patch
        base, lib, suite, body, names, commands = self.worker_fixture(False)
        self.git("checkout", "-qb", "test-before-project")
        body = body.replace("# part: first", '# part: first\nsays "sample" "#" "$LIB_DIR/sample_a.sh"')
        suite.write_text(body)
        self.commit("check a standalone command")
        worker = self.git("rev-parse", "HEAD")
        report = self.result.with_name("worker")
        report.write_text("revise review-first — also check the existing command")
        with (lib / "common.sh").open("a") as out:
            out.write("\n# project input\n")
        self.commit("change a project input")
        heads = [worker, self.git("rev-parse", "HEAD")]
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [report, self.result]), [range(2)])
            with self.assertRaises(SystemExit):
                stack.integration_ranges(base, heads, [self.result, report])

    def worker_fixture(self, new_part):
        import integration_gate as gate
        self.integration_heads(2)
        lib = self.repo / "templates/review/lib"
        shutil.copy2(Path(__file__).with_name("scripts-key.sh"), self.repo / "tools/scripts-key.sh")
        suite = lib / "selftest.sh"
        source = Path(__file__).resolve().parents[1] / "templates/review"
        shutil.copy2(source / "selftest-inputs.json", lib.parent)
        shutil.copy2(source / "lib/standards-issue.sh", lib)
        names = ("sample_a", "sample_b", "sample_c")
        for name in names:
            (lib / (name + ".sh")).write_text('#!/bin/bash\n. "$LIB_DIR/common.sh"\nnames_next_step\n')
        helper = (source / "lib/selftest.sh").read_text().split("\nsays() {\n")[1].split("\n}")[0]
        body = "#!/bin/bash\nexit 0\n\n# suite: fixtures\nFAILURES=0\nsays() {\n" + helper
        body += "\n}\n# suite: review\n"
        if new_part:
            body += 'echo ready\n'
        for part in ("first", "second"):
            if new_part and part == "first":
                continue
            body += f'# part: {part}\nsays "{part}" "#" "$LIB_DIR/device.sh"\n'
        for name in ("publish", "setup", "update", "tools"):
            body += f"# suite: {name}\ntrue\n"
        body += '# suite: finish\n[ "$FAILURES" -eq 0 ] || { echo "$FAILURES case(s) failed"; exit 1; }\n'
        suite.write_text(body)
        manifest = self.repo / "tools/project-inputs.json"
        spec = json.loads(manifest.read_text())
        # Both real scripts replaced the fixture stubs above.
        original = json.loads(Path(__file__).with_name("project-inputs.json").read_text())
        for key in ("tools/scripts-key.sh", "templates/review/lib/standards-issue.sh"):
            spec["shell_readers"][key] = original["shell_readers"][key]
        commands = gate.command_inputs(self.repo)
        spec["readers"] = gate.scenario_signature(self.repo, commands)
        manifest.write_text(json.dumps(spec))
        self.commit("separate programs")
        base = self.git("rev-parse", "HEAD")
        return base, lib, suite, body, names, commands

    def check_worker_batches(self, *, add_command, new_part=False):
        import integration_gate as gate
        import stack
        from unittest.mock import patch
        base, lib, suite, body, names, commands = self.worker_fixture(new_part)
        self.git("checkout", "-qb", "commands-with-tests")
        heads, reports = [], []
        for name, part in zip(names, ("first", "second", "first")):
            path = lib / (name + ".sh")
            self.assertIn(path.relative_to(self.repo).as_posix(), commands)
            if add_command and name == names[0]:
                (self.repo / "tools/example_helper.py").write_text("print('ready')\n")
            with path.open("a") as out:
                out.write(f"\necho {name}\n")
            marker = f"# part: {part}\n"
            check = f'says "{name}" "echo {name}" "$LIB_DIR/{name}.sh"'
            if marker not in body:
                body = body.replace("# suite: publish", marker + check + "\n# suite: publish")
            else:
                end = body.index("\n#", body.index(marker) + len(marker))
                body = body[:end] + "\n" + check + body[end:]
            report = self.result.with_name(name)
            report.write_text(f"revise review-{part} — verify additional output from {name}")
            reports.append(report)
            suite.write_text(body)
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, reports),
                             [range(2), range(2, 3)])
            import runpy
            checks = runpy.run_path(self.env["REAL_CHECK"])
            with tempfile.TemporaryDirectory() as tmp, stack.checkout(Path(tmp), "tip", heads[1]) as tip:
                def problems(report):
                    diagnostics = []
                    gate.check_transition(self.repo, tip, report.read_text(), diagnostics,
                                          checks["USER_ASKS"], checks["asks_of_user"], checks["cases_of"],
                                          checks["lost_cases"], checks["says_why"], checks["load"],
                                          checks["check_workers"])
                    return diagnostics

                self.assertTrue(problems(reports[1]))
                with stack.integration_report(reports[:2]) as combined:
                    self.assertEqual(problems(combined), [])
                self.assertNotIn("review-first", reports[1].read_text())

    def test_permission_names_do_not_join_unrelated_shell_commands(self):
        import integration_gate as gate
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        lib = self.repo / "templates/review/lib"
        # device.sh is now run by the gate. Use four permission-only commands.
        commands = [lib / name for name in ("setup-check.sh", "standstill.sh", "stop.sh", "times.sh")]
        settings = lib.parent / "project/settings.example.json"
        settings.parent.mkdir(exist_ok=True)
        config = json.loads(settings.read_text()) if settings.exists() else {}
        allow = config.setdefault("permissions", {}).setdefault("allow", [])
        allow.extend(f"Bash(CodingStandards/templates/review/lib/{path.name}:*)" for path in commands)
        settings.write_text(json.dumps(config))
        header = '#!/bin/bash\n. "$LIB_DIR/common.sh"\nnames_next_step\n'
        issue = lib / "standards-issue.sh"
        issue.write_text(header + issue.read_text())
        for path in commands:
            path.write_text(header + "echo old\n")
        manifest = self.repo / "tools/project-inputs.json"
        spec = json.loads(manifest.read_text())
        # The fixture just added a source header to the local issue stub.
        spec["shell_readers"]["templates/review/lib/standards-issue.sh"] = hashlib.sha256(issue.read_bytes()).hexdigest()
        readers = gate.command_inputs(self.repo)
        self.assertTrue(all(path.relative_to(self.repo).as_posix() in readers for path in commands))
        spec["readers"] = gate.scenario_signature(self.repo, readers)
        manifest.write_text(json.dumps(spec))
        self.commit("separate entry points")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "entries")
        heads = []
        for path in commands:
            path.write_text(header + "echo revised\n")
            self.commit(path.name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*4), [range(4)])


class CommandInputs(unittest.TestCase):
    def test_isolated_shell_tests_follow_their_actual_libraries(self):
        import stack
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "copy"
            shutil.copytree(source, root, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            lib = root / "templates/review/lib"
            tests = {str(p.relative_to(root)) for p in (root / "tools").glob("test-*.sh")}
            def chosen(path):
                return tests.intersection(stack.command_checks(root, path))
            guide = root / "guide.md"
            guide.write_text("A guide.\n")
            self.assertEqual(chosen(guide), set())
            self.assertEqual(chosen(lib / "common.sh"), tests)
            self.assertEqual(chosen(lib / "times.sh"), {"tools/test-flaky-owner.sh"})
            self.assertEqual(chosen(lib / "e2e-gate.sh"), {
                "tools/test-transfer-current.sh", "tools/test-member-evidence.sh",
                "tools/test-shared-stack.sh"})
            skill = root / ".agents/skills/next/SKILL.md"
            self.assertEqual(chosen(skill), {"tools/test-stack-arguments.sh"})
            self.assertEqual(chosen(root / "templates/review/project/review-policy.md"),
                             {"tools/test-shared-stack.sh"})
            # Shared delivery uses the default prompts via review.sh, even
            # when the reviewer itself is a stand-in.
            for prompt in ("reviewer.md", "maintainer.md"):
                source = lib / "prompts" / prompt
                self.assertEqual(chosen(source), {"tools/test-shared-stack.sh"})
                self.assertFalse(chosen(root / "unrelated" / prompt))
                link = root / ("alias-" + prompt)
                link.symlink_to(source)
                self.assertIn("tools/test-shared-stack.sh", chosen(link))
            alias = root / "alias.md"
            alias.symlink_to(skill)
            self.assertIn("tools/test-stack-arguments.sh", chosen(alias))
            self.assertFalse(chosen(root / "unrelated/SKILL.md"))
            self.assertIn("tools/test-published-stack.sh", chosen(lib / "shared_build.py"))
            for name in ("batch.sh", "shared_build.py"):
                self.assertIn("tools/test-combine.sh", chosen(lib / name))
            self.assertFalse(chosen(lib / "selftest.sh"))
            test = "tools/test-qa-proof.sh"
            with (root / test).open("a") as out:
                out.write('cat "$guide"\n')
            self.assertIn(test, chosen(guide))
            helper = lib / "common.sh"
            helper.rename(lib / "saved.sh")
            helper.symlink_to("saved.sh")
            self.assertEqual(chosen(guide), tests)
            helper.unlink()
            (lib / "saved.sh").rename(helper)
            with helper.open("a") as out:
                out.write('cat "$guide"\n')
            self.assertEqual(chosen(guide), tests)

    def test_equal_document_names_keep_their_own_readers(self):
        import stack
        root = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "project"
            shutil.copytree(root, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            nested = copy / "templates" / "example" / "README.md"
            nested.parent.mkdir(exist_ok=True)
            nested.write_text("A different guide")
            reader = "tools/test_check_reach.py"
            self.assertIn(reader, stack.command_checks(copy, copy / "README.md"))
            self.assertNotIn(reader, stack.command_checks(copy, nested))
            with (copy / reader).open("a") as out:
                out.write("\nGUIDE = (Path(__file__).parents[1] / 'templates' / 'example' / 'README.md').read_text()\n")
            self.assertIn(reader, stack.command_checks(copy, nested))

    def test_post_merge_command_is_local_until_a_scenario_reads_it(self):
        import integration_gate as gate
        import stack
        source = Path(__file__).resolve().parents[1]
        issue = "templates/review/lib/standards-issue.sh"
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "copy"
            shutil.copytree(source, root, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            commands = gate.command_inputs(root)
            self.assertIn(issue, commands)
            tests = set(stack.command_checks(root, root / issue, standalone=commands))
            self.assertIn("tools/test_selftest_inputs.py", tests)
            for name in ("tools/stack.py", "tools/whole-way.py", "templates/review/lib/land.sh"):
                path = root / name
                original = path.read_bytes()
                path.write_bytes(original + b'\n"standards-issue.sh"\n')
                self.assertNotIn(issue, gate.command_inputs(root), name)
                refreshed = json.loads((root / "tools/project-inputs.json").read_text())["fixed_paths"]
                refreshed[name] = hashlib.sha256(path.read_bytes()).hexdigest()
                self.assertNotIn(issue, gate.command_inputs(root, reviewed=refreshed), name)
                path.write_bytes(original)

    def test_project_calls_are_distinct_from_comments_and_source_exclusions(self):
        import integration_gate as gate
        import stack
        root = Path(__file__).resolve().parents[1]
        lib = Path("templates/review/lib")
        standalone = gate.audited_commands(root)
        stop, hook = (str(lib / name) for name in ("stop.sh", "standstill.sh"))
        self.assertTrue({stop, hook} <= standalone)
        for script, reader in ((stop, str(lib / "task-run.sh")), (hook, "tools/stack.py")):
            readers = set()
            tests = set(stack.command_checks(root, root / script, readers, standalone=standalone))
            self.assertNotIn(reader, readers)
            if script == stop:
                self.assertIn("tools/acts.sh", readers)
            else:
                self.assertIn("tools/test_selftest_inputs.py", tests)
        with tempfile.TemporaryDirectory() as folder:
            copy = Path(folder) / "project"
            shutil.copytree(root, copy, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            with (copy / lib / "task-run.sh").open("a") as out:
                out.write('\n"$LIB_DIR/stop.sh"\n')
            self.assertNotIn(stop, gate.command_inputs(copy))
            readers = set()
            list(stack.command_checks(copy, copy / stop, readers, standalone=standalone))
            self.assertIn(str(lib / "task-run.sh"), readers)

    def test_diagnostics_and_real_command_reads_are_distinct(self):
        import integration_gate as gate
        import stack
        root = Path(__file__).resolve().parents[1]
        commands = gate.audited_commands(root)
        lib = Path("templates/review/lib")
        timing, batch = (str(lib / name) for name in ("times.sh", "batch.sh"))
        self.assertIn(timing, commands)
        # Joint decisions now run during integration. Neither their entry point
        # nor their report reader is a standalone command.
        self.assertNotIn(batch, commands)
        self.assertNotIn(str(lib / "batch_decisions.py"), commands)
        readers = set()
        tests = set(stack.command_checks(root, root / timing, readers, standalone=commands))
        self.assertIn("tools/test-flaky-owner.sh", tests)
        self.assertNotIn(batch, readers)
        self.assertNotIn(str(lib / "autotests.sh"), readers)
        for line in ('echo "$(bash target.sh)" >&2', 'echo "`target.sh`" >&2', 'bash target.sh'):
            self.assertIn("target.sh", gate.executable_lines(line))

    def test_permissions_are_not_hooks_or_dynamic_loaders(self):
        import integration_gate as gate
        source = Path(__file__).resolve().parents[1]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "copy"
            shutil.copytree(source, root, symlinks=True, ignore=shutil.ignore_patterns(".git", "__pycache__"))
            commands = gate.audited_commands(root)
            # device.sh now runs in the iOS gate and the attachment hook.
            self.assertNotIn("templates/review/lib/device.sh", commands)
            name = "templates/review/lib/standstill.sh"
            self.assertIn(name, commands)
            self.assertNotIn("templates/review/lib/review.sh", commands)
            self.assertNotIn("templates/review/lib/publish.sh", commands)
            settings = root / "templates/review/project/settings.example.json"
            contents = settings.read_bytes()
            data = json.loads(contents)
            data["permissions"]["allow"].append(f"Bash(CodingStandards/{name}:*)")
            settings.write_text(json.dumps(data))
            self.assertIn(name, gate.command_inputs(root))
            data["hooks"] = {"command": name}
            settings.write_text(json.dumps(data))
            self.assertNotIn(name, gate.command_inputs(root))
            settings.write_bytes(contents)
            reader = root / "templates/review/lib/permissions.py"
            with reader.open("a") as out:
                out.write('\nsubprocess.run(["bash", "standstill.sh"])\n')
            self.assertNotIn(name, gate.command_inputs(root))
            self.assertIsNone(gate.audited_commands(root))

    def test_shell_unit_audit_is_invalid_after_a_reader_edit(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            reader = lib / "device.sh"
            shutil.copyfile(Path(__file__).resolve().parents[1] /
                            "templates/review/lib/device.sh", reader)
            tools = root / "tools"
            tools.mkdir()
            test = tools / "test_observer.py"
            test.write_text('name = "device.sh"\n')
            module = tools / "test_independent.py"
            module.write_text("answer = 42\n")
            def selected():
                return "tools/test_observer.py" in stack.command_checks(root, module)
            self.assertFalse(selected())
            with reader.open("a") as out:
                out.write('python3 "$unit"\n')
            self.assertTrue(selected())

    def test_unrelated_unit_does_not_schedule_the_entire_checker(self):
        import stack
        root = Path(__file__).resolve().parents[1]
        candidate = root / "tools/test_independent_example.py"
        checks = set(stack.command_checks(root, candidate))
        self.assertNotIn("tools/test_integration_gate.py", checks)
        self.assertNotIn("tools/test_check_reach.py", checks)
        self.assertNotIn("tools/test-transfer-current.sh", checks)
        with tempfile.TemporaryDirectory() as tmp:
            copy = Path(tmp)
            (copy / "tools").mkdir()
            script = copy / "tools/test-transfer-current.sh"
            shutil.copyfile(root / "tools/test-transfer-current.sh", script)
            module = copy / "tools" / candidate.name
            module.write_text("answer = 42\n")
            self.assertNotIn("tools/test-transfer-current.sh", stack.command_checks(copy, module))
            with script.open("a") as out:
                out.write('python3 "$unit"\n')
            self.assertIn("tools/test-transfer-current.sh", stack.command_checks(copy, module))
        # A known input continues to select its actual reader.
        source = root / "templates/review/lib/session_outputs.py"
        self.assertIn("tools/test_disk_outputs.py", stack.command_checks(root, source))

    def test_checked_in_reader_inventory_supports_shared_project_checks(self):
        import integration_gate as gate
        # A fixture that writes its own inventory cannot detect a stale
        # checkout after a merge. Use the actual scripts and committed inputs.
        root = Path(__file__).resolve().parents[1]
        self.assertIsNotNone(gate.audited_commands(root),
                             "Review reader changes with tools/preflight.py --review-inputs")

    def test_suite_body_changes_keep_reader_audit_but_not_test_results(self):
        import integration_gate as gate
        import runpy
        snapshot = runpy.run_path(str(Path(__file__).with_name("whole-way.py")))["snapshot_key"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "base"
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "tools").mkdir()
            launcher = "#!/bin/bash\nwait \"$worker\"\nexit 0\n\n# suite: fixtures\n"
            suite = lib / "selftest.sh"
            suite.write_text(launcher + "echo first\n")
            commands = ["tools/report.py"]
            (root / commands[0]).write_text("print(1)\n")
            manifest = dict(readers=gate.scenario_signature(root, commands), standalone=commands)
            (root / "tools/project-inputs.json").write_text(json.dumps(manifest))
            after = Path(tmp) / "after"
            shutil.copytree(root, after)
            updated = after / suite.relative_to(root)
            updated.write_text(launcher + "echo second\n")
            self.assertEqual(gate.audited_commands(after), set(commands))
            self.assertFalse(gate.same_project_readers(root, after, snapshot))
            for changed in ("echo changed\n" + launcher, "echo no_boundary\n"):
                updated.write_text(changed)
                self.assertIsNone(gate.audited_commands(after))

    def test_refresh_requires_separate_review_of_each_late_command(self):
        import preflight
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("tools", "templates/review/lib", ".githooks"):
                (root / name).mkdir(parents=True)
            (root / "update.sh").write_text("echo ready")
            names = ("tools/stack.py", "tools/merge.sh")
            original = hashlib.sha256(b"# old").hexdigest()
            spec = dict(fixed_paths={}, after_merge={})
            for name in names:
                (root / name).write_text("# new")
                spec["fixed_paths"][name] = original
                spec["after_merge"][name] = dict(sha256=original, commands={name + ".late": "after landing"})
            manifest = root / "tools/project-inputs.json"
            manifest.write_text(json.dumps(spec))
            for token in (None, "obsolete"):
                with self.assertRaises(ValueError) as error:
                    preflight.review_inputs(root, token)
                for name in names:
                    self.assertIn(name + ".late", str(error.exception))
                self.assertEqual(json.loads(manifest.read_text()), spec)
            del spec["after_merge"][names[0]]
            fresh = hashlib.sha256((root / names[1]).read_bytes()).hexdigest()
            spec["after_merge"][names[1]]["sha256"] = fresh
            manifest.write_text(json.dumps(spec))
            token = preflight.review_inputs(root)
            preflight.review_inputs(root, token)
            self.assertEqual(json.loads(manifest.read_text())["after_merge"], spec["after_merge"])
            (root / names[1]).write_text("# changed again")
            with self.assertRaisesRegex(ValueError, "merge.sh.late"):
                preflight.review_inputs(root, token)

    def test_review_is_bound_to_the_actual_reader_edits(self):
        import preflight
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for name in ("tools", "templates/review/lib", ".githooks"):
                (root / name).mkdir(parents=True)
            (root / "update.sh").write_text(". templates/review/lib/common.sh")
            reader = root / "templates/review/lib/common.sh"
            reader.write_text("echo $PWD")
            manifest = root / "tools/project-inputs.json"
            original = dict(fixed_paths={}, readers="old", independent_data="old")
            manifest.write_text(json.dumps(original))
            first = preflight.review_inputs(root)
            self.assertEqual(json.loads(manifest.read_text()), original)
            reader.write_text("echo $HOME")
            with self.assertRaises(ValueError):
                preflight.review_inputs(root, first)
            self.assertEqual(json.loads(manifest.read_text()), original)
            current = preflight.review_inputs(root)
            for mode in (0o644, 0o640, 0o600):
                manifest.chmod(mode)
                preflight.review_inputs(root, current)
                self.assertEqual(manifest.stat().st_mode & 0o777, mode)
            self.assertIsNotNone(gate.audited_commands(root))
            reader.write_text("cat tools/test_*.py")
            self.assertIsNone(gate.audited_commands(root))
            reader.unlink()
            reader.symlink_to(root / "update.sh")
            with self.assertRaises(ValueError):
                preflight.review_inputs(root)

    def test_unknown_reader_or_workflow_cannot_hide_a_later_module(self):
        import integration_gate as gate
        module = {"tools/test_a.py"}
        step = module, module
        for other in [({"guides/example.md"}, {"integration data"}),
                      ({"README.md"}, {"unaudited reader"}),
                      ({"templates/review/lib/example.sh"}, {"project"})]:
            for ordered in ([other, step], [step, other]):
                with self.subTest(ordered=ordered):
                    self.assertEqual(list(gate.integration_batches(ordered)),
                                     [range(1), range(1, 2)])

    def test_audited_project_excludes_only_new_regular_unit_modules(self):
        import integration_gate as gate
        import runpy
        key = runpy.run_path(str(Path(__file__).with_name("whole-way.py")))["snapshot_key"]
        with tempfile.TemporaryDirectory() as tmp:
            base, tip = Path(tmp, "base"), Path(tmp, "tip")
            for folder in ("tools", "templates", ".githooks"):
                (base / folder).mkdir(parents=True)
            (base / "update.sh").write_text("exit 0")
            (base / "tools/example.py").write_text("pass")
            (base / "tools/whole-way.py").write_text("pass")
            spec = dict(standalone=["tools/example.py"],
                        readers=gate.scenario_signature(base, {"tools/example.py"}))
            (base / "tools/project-inputs.json").write_text(json.dumps(spec))
            shutil.copytree(base, tip)
            for name in ("test_a.py", "test_b.py"):
                (tip / "tools" / name).write_text("import unittest")
            same = gate.same_project_readers
            self.assertTrue(same(base, tip, key))
            (base / "tools/test_a.py").write_text("import unittest; value = 2")
            self.assertTrue(same(base, tip, key))
            (base / "README.md").write_text("before")
            (tip / "README.md").write_text("after")
            self.assertTrue(same(base, tip, key))
            path = tip / "tools/test_b.py"
            path.chmod(0o755)
            self.assertFalse(same(base, tip, key))
            path.unlink()
            path.symlink_to("example.py")
            self.assertFalse(same(base, tip, key))
            path.unlink()
            (tip / "tools/whole-way.py").write_text("import test_a")
            self.assertFalse(same(base, tip, key))

    def test_dynamic_loader_change_invalidates_command_audit(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            (root / "templates").mkdir()
            (root / ".githooks").mkdir()
            (root / "update.sh").write_text("exit 0")
            command = "tools/example.py"
            (root / command).write_text("def run(): pass")
            reader = root / "tools/whole-way.py"
            reader.write_text("pass")
            manifest = root / "tools/project-inputs.json"
            manifest.write_text(json.dumps(dict(standalone=[command],
                readers=gate.scenario_signature(root, {command}))))
            self.assertEqual(gate.standalone_commands(root), {command})
            (root / command).write_text("def main(): pass")
            self.assertEqual(gate.standalone_commands(root), {command})
            unit = root / "tools/test_independent.py"
            unit.write_text("import decimal")
            self.assertEqual(gate.standalone_commands(root), {command})
            unit.write_text("import fractions")
            self.assertEqual(gate.standalone_commands(root), {command})
            unit.unlink()
            unit.symlink_to(reader)
            self.assertFalse(gate.standalone_commands(root))
            unit.unlink()
            reader.write_text("for tool in lib.glob('*.py'): load(tool).run()")
            self.assertFalse(gate.standalone_commands(root))

    def test_checked_worker_prefix_can_use_the_next_project_tip(self):
        import integration_gate as gate
        suite = "templates/review/lib/selftest.sh"
        reader = "tools/test_local.py"
        first = ({suite}, {"worker:first", reader})
        second = ({suite}, {"worker:second", reader})
        project = ({"templates/review/lib/land.sh"}, {"project", reader})
        skills = ({".agents/skills/next/SKILL.md"}, {"integration data", reader})
        def batches(*changes):
            local = [paths & {suite} if any(x.startswith("worker:") for x in effects) else set()
                     for paths, effects in changes]
            return list(gate.integration_batches(changes, checked_locally=local))
        self.assertEqual(batches(first, second, project), [range(3)])
        independent = ({suite}, {"worker:second", "tools/test_other.py"})
        third = ({suite}, {"worker:third"})
        self.assertEqual(batches(first, independent, project), [range(3)])
        self.assertEqual(batches(first, independent, third, project), [range(4)])
        self.assertEqual(batches(first, independent, first, project), [range(2), range(2, 4)])
        for changed in (reader, "tools/test_other.py"):
            self.assertEqual(batches(first, independent, ({changed}, {changed})),
                             [range(2), range(2, 3)])
        guide = ({"guide.md"}, {"guide.md"})
        self.assertEqual(batches(first, second, guide), [range(3)])
        self.assertEqual(batches(first, guide, first), [range(2), range(2, 3)])
        # A later group can replace the reader without touching the suite.
        document = ({"notes.md"}, {reader})
        replacement = ({reader}, {"different"})
        self.assertEqual(batches(first, document, replacement), [range(1), range(1, 3)])
        self.assertEqual(batches(first, independent, second, guide), [range(2), range(2, 4)])
        self.assertEqual(list(gate.integration_batches(
            [first, independent, project], [{suite}, set(), set()])),
            [range(1), range(1, 2), range(2, 3)])
        self.assertEqual(batches(first, skills), [range(2)])
        self.assertEqual(batches(project, first), [range(1), range(1, 2)])
        self.assertEqual(batches(first, first, project), [range(1), range(1, 3)])
        for barrier in (({"templates/review/lib/selftest_groups.py"}, {"project"}),
                        ({suite}, {"self-test"}), ({"tools/stack.py"}, {"project"}),
                        ({"README.md"}, set()), ({reader}, {reader})):
            self.assertEqual(batches(first, barrier), [range(1), range(1, 2)])

    def test_command_changes_keep_their_own_transition(self):
        import integration_gate as gate
        commands = ["tools/a.py", "tools/b.py"]
        steps = [({key}, {key}) for key in commands]
        self.assertEqual(list(gate.integration_batches(steps)), [range(1), range(1, 2)])
        self.assertEqual(list(gate.integration_batches(steps, [{key} for key in commands])), [range(2)])

    def test_second_edit_to_same_helper_keeps_both_checks(self):
        import integration_gate as gate
        files = {"tools/a.py"}
        self.assertEqual(list(gate.integration_batches([(files, files)] * 2, [files, files])),
                         [range(1), range(1, 2)])
