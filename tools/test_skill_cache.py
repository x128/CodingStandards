"""Both offline checks must distinguish the skill discovery mode, never the session."""
import contextlib
import importlib.util
import io
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import stack

LIB = Path(__file__).resolve().parents[1] / "templates/review/lib"
SPEC = importlib.util.spec_from_file_location("groups", LIB / "selftest_groups.py")
groups = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(groups)


class Discovery(unittest.TestCase):
    def test_reuse(self):
        for provider in (None, "", "claude", "codex"):
            with self.subTest(provider=provider), tempfile.TemporaryDirectory() as tmp:
                self.exercise(Path(tmp).resolve(), provider)

    def exercise(self, root, provider):
        def prepare(group, folder):
            folder.mkdir()
            (folder / "common.sh").write_bytes((LIB / "common.sh").read_bytes())
            text = 'set -e\n. ../probe/common.sh\nskill_folder > observed\necho passed > finished\n'
            (folder / "run-group").write_text(text)
            return text

        (root / "fixture").mkdir()
        workers = Path(__file__).with_name("check_workers.py")
        if workers.is_file():
            (root / "tools").mkdir()
            shutil.copy2(workers, root / "tools")
        report = root / "report"
        report.write_text("unchanged")
        with contextlib.ExitStack() as edits:
            enter = edits.enter_context
            enter(patch.dict(os.environ, HOME=str(root), SELFTEST_COPY=str(root), SELFTEST_PASS=str(root / "sample")))
            if provider is None:
                os.environ.pop("EVAL_PROVIDER", None)
            else:
                os.environ["EVAL_PROVIDER"] = provider
            enter(patch.multiple(groups, ROOT=root, prepare=prepare, pieces=lambda: ("", ""),
                                 sections=lambda _: {"probe": ""}))
            enter(patch.object(groups.signal, "signal"))
            enter(patch.multiple(stack, ROOT=root, tree=lambda rev: rev,
                                 output=lambda *args: "" if "status" in args else "fixture"))
            enter(contextlib.redirect_stdout(io.StringIO()))
            seen = set()
            receipts = set()
            marker = root / "sample"
            os.environ.pop("EVAL_FALLBACK", None)
            for index, session in enumerate((None, "", "first", "second", None, None, "third")):
                if index == 5:
                    os.environ["EVAL_FALLBACK"] = "claude"
                    seen.clear()
                if session is None:
                    os.environ.pop("CODEX_THREAD_ID", None)
                else:
                    os.environ["CODEX_THREAD_ID"] = session
                work = root / str(index)
                work.mkdir()
                expected = subprocess.check_output(
                    ["bash", "-c", '. "$1"; skill_folder', "bash", LIB / "common.sh"],
                    cwd=work, text=True).strip()
                with patch.object(sys, "argv", ["groups", str(work)]):
                    self.assertEqual(groups.main(), 0)
                receipts.add(groups.receipt(marker.name, groups.context()))
                self.assertCountEqual(marker.read_text().splitlines(), receipts)
                actual = work / "probe-work/observed"
                # Use a private test directory and stand-ins for archive and integration.
                with patch.object(subprocess, "check_output", return_value=b""), \
                        patch.object(subprocess, "run") as run:
                    stack.gate("revision", report)
                self.assertEqual((actual.exists(), run.called), (expected not in seen,) * 2)
                if actual.exists():
                    self.assertEqual(actual.read_text().strip(), expected)
                seen.add(expected)
            before = marker.read_bytes()
            with patch.object(sys, "argv", ["groups", str(work)]), \
                    patch.object(groups, "run", return_value=False):
                self.assertEqual(groups.main(), 1)
            self.assertEqual(marker.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
