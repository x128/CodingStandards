"""Small input fixtures. Never invoke a worker or read the real cache."""
import json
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
        table = dict.fromkeys(groups.GROUPS, [])
        table["tools"] = tools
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

    def test_invalid_input(self):
        (self.tree / "untracked-by-outer-key").touch()
        for name in ("../outside", "/tmp/outside", "tools/missing", "untracked-by-outer-key"):
            with self.subTest(name=name):
                self.declare([name])
                with self.assertRaises((ValueError, FileNotFoundError)):
                    self.keys()


if __name__ == "__main__":
    unittest.main()
