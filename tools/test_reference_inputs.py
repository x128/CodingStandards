"""Verify text probe dependencies without executing any project scripts."""
from pathlib import Path
import runpy
import tempfile
import unittest

runner = runpy.run_path(str(Path(__file__).with_name("whole-way.py")))


class ReferenceInputs(unittest.TestCase):
    def test_incomplete_directory_scan_cannot_authorize_reuse(self):
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "standards").mkdir()
            (root / "AGENTS.md").write_text("Instructions")
            with patch("os.scandir", side_effect=PermissionError("unreadable")):
                with self.assertRaises(PermissionError):
                    runner["reference_inputs"](root, {})

    def test_unreadable_text_cannot_share_a_presence_only_result(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            (root / "AGENTS.md").write_text("Run `sample.sh`.")
            (root / "sample.sh").write_bytes(b"\xff")
            with self.assertRaises(UnicodeDecodeError):
                runner["reference_inputs"](root, {}, set())

    def test_only_named_commands_and_their_sources_affect_replay(self):
        with tempfile.TemporaryDirectory() as work:
            root = Path(work)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            tools = root / "tools"
            tools.mkdir()
            (root / "AGENTS.md").write_text("Run `sample.sh --check` and `python3 helper.py`")
            (lib / "sample.sh").write_text('source "$LIB_DIR/old.sh"')
            (tools / "helper.py").write_text("print('ok')")
            faults = {"one": (runner["TEXT_WAY"], "sample.sh", "old.sh", "new.sh")}

            def snapshot():
                return runner["reference_inputs"](root, faults)

            baseline = snapshot()
            self.assertTrue(baseline)
            (tools / "test_unrelated.py").write_text("unrelated")
            self.assertEqual(snapshot(), baseline)
            for name in ("old.sh", "new.sh", "helper.py"):
                with self.subTest(name=name):
                    path = lib / name
                    path.write_text("changed")
                    self.assertNotEqual(snapshot(), baseline)
                    path.unlink()
            (tools / "helper.py").write_text("changed")
            self.assertNotEqual(snapshot(), baseline)


if __name__ == "__main__":
    unittest.main()
