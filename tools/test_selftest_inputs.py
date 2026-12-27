"""Small input fixtures. Never invoke a worker or read the real cache."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]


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
        self.inputs = self.tree / "templates/review/selftest-inputs.json"
        self.declare(["tools/one"])
        self.start = self.key()

    def declare(self, tools):
        table = dict.fromkeys(("review", "publish", "setup", "update", "tools"), [])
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


if __name__ == "__main__":
    unittest.main()
