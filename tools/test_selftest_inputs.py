"""Small input fixtures. Use only synthetic workers and a temporary cache."""
import contextlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import sys
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]

sys.path.insert(0, str(ROOT / "templates/review/lib"))
import selftest_groups as groups


class Inputs(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.folder = Path(temporary.name)
        self.tree = self.folder / "src"
        for name in ("templates/review/lib", "tools", ".claude", ".githooks"):
            (self.tree / name).mkdir(parents=True)
        for name in ("VERSION", "update.sh", "tools/one", "tools/two"):
            (self.tree / name).write_text("same")
        script = self.tree / groups.SCRIPT
        script.write_text("".join(f"# suite: {name}\ntrue\n"
                                  for name in ("fixtures", *groups.GROUPS, "finish")))
        self.runner = self.tree / groups.LIB / "selftest_groups.py"
        shutil.copyfile(groups.__file__, self.runner)
        self.inputs = self.tree / "templates/review/selftest-inputs.json"
        self.declare(["tools/one"])
        self.start = self.key()

    def declare(self, tools):
        table = {name: dict(files=[], exclude=[]) for name in groups.GROUPS}
        table["tools"]["files"] = tools
        self.inputs.write_text(json.dumps(table))

    def command(self):
        return subprocess.run([ROOT / "tools/scripts-key.sh", self.tree],
                              text=True, capture_output=True)

    def key(self):
        result = self.command()
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(result.stdout.strip())
        return result.stdout.strip()

    def test_incomplete(self):
        (self.tree / "update.sh").unlink()
        result = self.command()
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(result.stdout)

    def test_executable(self):
        (self.tree / "tools/one").chmod(0o755)
        self.assertNotEqual(self.start, self.key())

    def test_version_and_hook(self):
        (self.tree / "VERSION").write_text("next")
        version = self.key()
        self.assertNotEqual(self.start, version)
        (self.tree / ".githooks/one").touch()
        self.assertNotEqual(version, self.key())

    def test_link(self):
        link = self.tree / "templates/probe"
        link.symlink_to("../tools/one")
        first = self.key()
        link.unlink()
        link.symlink_to("../tools/two")
        self.assertNotEqual(first, self.key())

    def test_relocation(self):
        other = self.folder / "another"
        shutil.copytree(self.tree, other)
        self.tree = other
        self.assertEqual(self.start, self.key())

    def keys(self, environment="fixture"):
        with patch.object(groups, "ROOT", self.tree), tempfile.TemporaryDirectory() as work:
            result = {}
            for suite in groups.GROUPS:
                root = Path(work) / suite
                launcher = groups.prepare(suite, root)
                result[suite] = groups.fingerprint(root, launcher, environment)
            return result

    def test_tracker_and_standstill_scope(self):
        table = json.loads(self.inputs.read_text())
        for suite in table:
            table[suite]["exclude"] = groups.inputs(suite)[1]
        self.inputs.write_text(json.dumps(table))
        for name in ("standards-issue.sh", "standstill.sh", "common.sh", "overfit.py"):
            with self.subTest(name=name):
                script = self.tree / groups.LIB / name
                script.write_text("original")
                before = self.keys()
                script.write_text("changed")
                changed = {k for k, v in self.keys().items() if before[k] != v}
                # as-asked imports overfit, so both shared files must invalidate every suite.
                expected = set(table) if name in ("common.sh", "overfit.py") else {"setup", "update", "tools"}
                self.assertEqual(changed, expected)

    def test_runner_is_always_shared(self):
        table = json.loads(self.inputs.read_text())
        table["review"]["exclude"] = [self.runner.name]
        self.inputs.write_text(json.dumps(table))
        with self.assertRaises(ValueError):
            self.keys()

    def test_scope(self):
        first = self.keys()
        self.declare(["tools/one", "tools/two"])
        second = self.keys()
        self.assertEqual([k for k in first if first[k] != second[k]], ["tools"])
        self.assertTrue(all(second[k] != v for k, v in self.keys("other").items()))
        self.runner.write_text("# changed runner")
        self.assertTrue(all(second[k] != v for k, v in self.keys().items()))

    def test_link_must_stay_inside_worker(self):
        link = self.tree / "tools/link"
        link.symlink_to("one")
        self.declare(["tools/one", "tools/two", "tools/link"])
        first = self.keys()
        link.unlink()
        link.symlink_to("two")
        self.assertNotEqual(first["tools"], self.keys()["tools"])
        self.declare(["tools/link"])
        with self.assertRaises((ValueError, FileNotFoundError)):
            self.keys()
        link.unlink()
        link.symlink_to(self.tree / "tools/one")
        with self.assertRaises(ValueError):
            self.keys()

    def test_changed_worker_mode(self):
        before = self.keys()
        (self.tree / "tools/one").chmod(0o755)
        after = self.keys()
        self.assertEqual([k for k in before if before[k] != after[k]], ["tools"])

    def test_relative_link_chain_inside_copy(self):
        (self.tree / "tools/indirect").symlink_to("one")
        (self.tree / "tools/link").symlink_to("indirect")
        self.assertNotEqual(self.start, self.key())

    def test_link_cannot_leave_and_return(self):
        (self.folder / "outside").mkdir()
        (self.tree / "tools/link").symlink_to("../../outside/../src/tools/one")
        self.assertNotEqual(self.command().returncode, 0)

    def test_non_executable_guard_cannot_skip_merge_tests(self):
        source = (ROOT / groups.SCRIPT).read_text()
        start = source.index('guard="$lib/../../../.claude/hooks/by-self-improve.sh"')
        end = source.index("# suite: finish", start)
        probe = source[start:source.index("  guarded()", start)]
        probe += "  exit 42\n" + source[source.rindex("\nfi\n", start, end):end]
        probe = 'lib=$1\nfail_setup() { exit 1; }\n' + probe
        guard = self.tree / ".claude/hooks/by-self-improve.sh"
        guard.parent.mkdir()
        for mode, expected in ((None, 1), (0o644, 1), (0o755, 42)):
            if mode:
                guard.touch()
                guard.chmod(mode)
            with self.subTest(mode=mode):
                result = subprocess.run(["bash", "-c", probe, "test", self.tree / groups.LIB])
                self.assertEqual(result.returncode, expected)

    def test_external_manifest(self):
        external = self.folder / "outside"
        self.inputs.rename(external)
        self.inputs.symlink_to(external)
        self.assertNotEqual(self.command().returncode, 0)
        with self.assertRaises(ValueError):
            self.keys()

    @staticmethod
    def slot(stop):
        return contextlib.nullcontext(True)

    def test_shell_startup_is_private(self):
        self.addCleanup(os.umask, os.umask(0o077))
        startup = self.folder / "startup"
        startup.write_text("exit 7\n")
        script = self.tree / groups.SCRIPT
        script.write_text(script.read_text().replace(
            "# suite: fixtures", "# suite: fixtures\n"
            '[[ $(umask) == 0022 ]] || exit 1\n'
            '[[ -z ${GIT_INDEX_FILE+x} && -z ${PYTHONPATH+x} && -z ${UNKEYED+x} ]] || exit 1'))
        cache = self.folder / "cache"
        cache.mkdir()
        with patch.object(groups, "ROOT", self.tree), contextlib.redirect_stdout(io.StringIO()), \
                patch.dict(os.environ, BASH_ENV=str(startup), GIT_INDEX_FILE="external",
                           PYTHONPATH="external", UNKEYED="outside"):
            self.assertTrue(groups.run("tools", self.folder / "first", cache, "same", self.slot))
            startup.write_text("exit 8\n")
            self.assertTrue(groups.run("tools", self.folder / "fresh", cache, "different", self.slot))

    def test_private_home_reuses_pass(self):
        cache = self.folder / "cache"
        cache.mkdir()
        with patch.object(groups, "ROOT", self.tree), contextlib.redirect_stdout(io.StringIO()), \
                patch.dict(os.environ, EVAL_PROVIDER="codex"):
            for name in ("first", "second", "changed"):
                caller = self.folder / name
                caller.mkdir()
                os.environ.update(HOME=str(caller), CLAUDE_CONFIG_DIR=str(caller / "config"))
                if name == "changed":
                    os.environ["EVAL_PROVIDER"] = "claude"
                slot = self.fail if name == "second" else self.slot
                outer, worker = groups.selftest_context.contexts()
                if name == "first":
                    original = outer
                else:
                    self.assertNotEqual(original, outer)
                self.assertTrue(groups.run("tools", caller, cache, worker, slot))
        self.assertEqual(len([f for f in cache.glob("tools-*") if not f.suffix]), 2)

    def test_worker_home(self):
        caller = self.folder / "caller"
        caller.mkdir()
        config = caller / ".gitconfig"
        settings = "[commit]\n    gpgSign = true\n[selftest]\n    outside = yes\n"
        config.write_text(settings)
        external = caller / "claude"
        external.mkdir()
        script = self.tree / groups.SCRIPT
        script.write_text(script.read_text().replace("# suite: fixtures", """# suite: fixtures
test -d "$HOME" && test -d "$CLAUDE_CONFIG_DIR" || exit 1
if git config --get selftest.outside >/dev/null; then exit 3; fi
touch "$CLAUDE_CONFIG_DIR/used" || exit 4
git init -q -b main && git -c user.email=test@example.com -c user.name=test commit -qm start --allow-empty || exit 5
"""))
        cache = self.folder / "cache"
        cache.mkdir()
        with patch.object(groups, "ROOT", self.tree), contextlib.redirect_stdout(io.StringIO()), \
                patch.dict(os.environ, HOME=str(caller), CLAUDE_CONFIG_DIR=str(external)):
            self.assertTrue(groups.run("tools", self.folder / "probe", cache, "same", self.slot))
        self.assertEqual(config.read_text(), settings)
        self.assertFalse((external / "used").exists())

    def test_no_pass_for_empty_programs(self):
        parts = dict.fromkeys(("fixtures", *groups.GROUPS, "finish"), "true\n")
        for group in parts:
            for body in ("", "  \n# comment only\n"):
                with self.subTest(group=group, body=body), self.assertRaises(ValueError):
                    groups.sections({**parts, group: body})
        with self.assertRaises(ValueError):
            groups.sections({**parts, "tools": "true\n# part: last\n# empty\n"})

    def test_executions(self):
        script = self.tree / groups.SCRIPT
        script.write_text("".join(f"# suite: {name}\necho {name} >> started\n"
                                  for name in ("fixtures", *groups.GROUPS, "finish")))
        cache = self.folder / "cache"
        cache.mkdir()
        link = self.tree / "tools/link"
        link.symlink_to("one")
        self.declare(["tools/one", "tools/two", "tools/link"])
        source = self.tree / "tools/one"
        source.chmod(0o644)

        def check(expected, environment="first"):
            with tempfile.TemporaryDirectory() as work, patch.object(groups, "ROOT", self.tree), \
                    contextlib.redirect_stdout(io.StringIO()):
                slots = []
                def acquire(stop):
                    slots.append(suite)
                    return self.slot(stop)
                for suite in groups.GROUPS:
                    self.assertTrue(groups.run(suite, Path(work), cache, environment, acquire))
                    log = Path(work) / (suite + "-work") / "started"
                    if suite in expected:
                        self.assertEqual(log.read_text().splitlines(), ["fixtures", suite, "finish"])
                    else:
                        self.assertFalse(log.exists())
                self.assertEqual(slots, list(expected))
        check(groups.GROUPS)
        check([])
        source.write_text("revised")
        check(["tools"])
        source.chmod(0o755)
        check(["tools"])
        source.chmod(0o750)  # Git stores the same executable file in both cases.
        check([])
        self.assertEqual(source.stat().st_mode & 0o777, 0o750)
        link.unlink()
        link.symlink_to("two")
        check(["tools"])
        (self.tree / groups.LIB / "helper.sh").touch()
        (self.tree / groups.LIB / "common.sh").touch()
        check(groups.GROUPS)
        table = json.loads(self.inputs.read_text())
        table["review"]["exclude"] = ["common.sh"]
        self.inputs.write_text(json.dumps(table))
        check(["review"])
        check(groups.GROUPS, "second")
        check([], "second")

    def test_ambiguous_declarations(self):
        manifest = self.inputs.read_text()
        for text in ('{"tools":{"files":["tools/missing"],"exclude":[]},' + manifest[1:],
                     manifest.replace('"files":', '"files":["tools/missing"],"files":', 1),
                     manifest.replace('"exclude":', '"exclude":["missing"],"exclude":', 1)):
            self.inputs.write_text(text)
            with self.subTest(text=text), self.assertRaises(ValueError):
                self.keys()

    def test_invalid_directory_link(self):
        # A trailing slash requires a directory even when pathlib normalizes it away.
        os.symlink("one/", self.tree / "tools/link")
        self.declare(["tools/one", "tools/link"])
        with self.assertRaises(NotADirectoryError):
            self.keys()
        self.assertNotEqual(self.command().returncode, 0)

    def test_admission_startup(self):
        startup = self.folder / "startup"
        startup.write_text("exit 0\n")
        env = dict(os.environ, BASH_ENV=str(startup))
        for tool in ("merge.sh", "scripts-key.sh"):
            with self.subTest(tool=tool):
                result = subprocess.run([ROOT / "tools" / tool], cwd=self.tree, env=env,
                                        capture_output=True, timeout=10)
                self.assertNotEqual(result.returncode, 0)

    def test_overlapping_inputs(self):
        for names in (["tools", "tools/one"], ["tools/one", "tools"],
                      [str(groups.LIB / "selftest_groups.py")], ["templates/review"]):
            self.declare(names)
            with self.subTest(names=names), self.assertRaises(ValueError):
                self.keys()

    def test_duplicate_entries(self):
        for field, names in (("files", ["tools/one", "tools/./one"]),
                             ("exclude", ["common.sh", "common.sh"])):
            table = json.loads(self.inputs.read_text())
            table["tools"][field] = names
            self.inputs.write_text(json.dumps(table))
            with self.subTest(field=field), self.assertRaises(ValueError):
                self.keys()
            self.declare(["tools/one"])

    def test_launcher_uses_project_inputs(self):
        # Stop at preflight. The private copy has no live test bodies.
        script = self.tree / groups.SCRIPT
        shutil.copy2(ROOT / ".gitignore", self.tree / ".gitignore")
        (self.tree / "tools/.DS_Store").touch()
        for folder in (".claude", ".githooks"):
            (self.tree / folder / "sample").touch()
        shutil.copy2(ROOT / groups.SCRIPT, script)
        for name in ("scripts-key.sh", "selftest_context.py"):
            shutil.copy2(ROOT / "tools" / name, self.tree / "tools" / name)
        (self.tree / "tools/preflight.py").write_text(
            'from pathlib import Path\n'
            'tools = Path(__file__).parent\n'
            'assert not (tools / ".DS_Store").exists()\n'
            'print("probe", (tools / "one").read_text())\n'
            'raise SystemExit(1)\n')
        startup = self.folder / "startup"
        startup.write_text("exit 0\n")
        ignore = self.folder / "ignore"
        ignore.write_text("tools/one\n")
        config = self.folder / "config"
        config.write_text(f'[core]\n    excludesFile = "{ignore}"\n')
        env = dict(PATH=os.environ["PATH"], HOME=str(self.folder), TMPDIR=str(self.folder))
        subprocess.run(["git", "init", "-q"], env=env, cwd=self.tree, check=True)
        (self.tree / ".git/info/exclude").write_text("tools/one\n")
        # A local archive program silently omits a required file. The copy must retain it.
        tar = self.folder / "tar"
        tar.write_text('#!/bin/sh\nif test "$1" = xf; then\n'
                       f'  exec "{shutil.which("tar")}" "$@" --exclude=tools/one\n'
                       f'fi\nexec "{shutil.which("tar")}" "$@"\n')
        tar.chmod(0o700)
        for setting in (dict(BASH_ENV=str(startup)), dict(GIT_CONFIG_GLOBAL=str(config)),
                        dict(PATH=str(self.folder) + os.pathsep + env["PATH"])):
            with self.subTest(setting=setting):
                result = subprocess.run([script], cwd=self.tree, env=dict(env, **setting),
                                        capture_output=True, text=True, timeout=15)
                self.assertEqual(result.returncode, 1)
                self.assertIn("probe same", result.stdout, result.stderr)

        # A tracked file remains an input even when ignored for new files.
        subprocess.run(["git", "add", "-f", "tools/one"], cwd=self.tree, env=env, check=True)
        with (self.tree / ".gitignore").open("a") as stream:
            stream.write("\ntools/one\n")
        env["GIT_INDEX_FILE"] = str(self.folder / "empty-index")
        result = subprocess.run([script], cwd=self.tree, env=env, capture_output=True,
                                text=True, timeout=15)
        self.assertIn("probe same", result.stdout, result.stderr)

    def test_invalid_input(self):
        (self.tree / "untracked-by-outer-key").touch()
        for name in ("../outside", "/tmp/outside", "tools/missing", "untracked-by-outer-key",
                     "tools/one/", "tools/one/."):
            with self.subTest(name=name):
                self.declare([name])
                with self.assertRaises((ValueError, FileNotFoundError)):
                    self.keys()


if __name__ == "__main__":
    unittest.main()
