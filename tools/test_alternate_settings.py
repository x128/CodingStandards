"""Exercise the matrix against actual settings files without starting a device."""
from pathlib import Path
import runpy
import tempfile
import unittest
from unittest.mock import Mock


class AlternateSettings(unittest.TestCase):
    def setUp(self):
        checker = runpy.run_path(str(Path(__file__).with_name("whole-way.py")))
        self.run_case = checker["set_otherwise"]
        self.broken = checker["Broken"]
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        world = self.world = Mock(project=tmp.name, root=tmp.name, level="off")
        self.write = lambda **values: checker["World"].settings(world, **values)
        world.settings = self.write
        self.config = Path(tmp.name) / ".review/land.conf"
        self.config.parent.mkdir()
        self.source = (Path(__file__).resolve().parents[1] /
                       "templates/review/project/land.conf").read_text()

    def test_existing_and_extended_templates(self):
        extended = 'E2E_IOS_TARGETED=no\nE2E_IOS_MODEL=""\nE2E_IOS_RUNTIME=""\n'
        for extra in ("", extended):
            for mode in ("merge", "pr", "push", "on", "off"):
                with self.subTest(extra=extra, mode=mode):
                    self.config.write_text(self.source + extra)
                    self.run_case(self.world, mode)
                    lines = self.config.read_text().splitlines()
                    self.assertIn("LANDING=" + mode, lines)
                    self.assertIn("E2E_IOS_TARGETED=yes", lines)
                    for key in ("E2E_IOS_MODEL", "E2E_IOS_RUNTIME"):
                        self.assertTrue(any(line.startswith(key + '="com.apple.') for line in lines))

    def test_unrecognised_setting_is_not_skipped(self):
        self.config.write_text(self.source + "\nUNTRIED_OPTION=yes\n")
        with self.assertRaisesRegex(self.broken, "UNTRIED_OPTION"):
            self.run_case(self.world, "pr")
        self.world.git.assert_not_called()

    def test_skipped_writes_stop_the_scenario(self):
        for key in ("E2E_IOS_MODEL", "E2E_TIMEOUT", "REMOTE"):
            with self.subTest(key=key):
                self.config.write_text(self.source)
                self.world.settings = lambda **kw: self.write(**{k: v for k, v in kw.items() if k != key})
                with self.assertRaisesRegex(self.broken, key):
                    self.run_case(self.world, "pr")


if __name__ == "__main__":
    unittest.main()
