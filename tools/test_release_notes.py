"""Offline publication and consumption of the same stable release."""
import contextlib
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "templates/review/lib"))
import release_notes as notes


class Notes(unittest.TestCase):
    def setUp(self):
        self.body = (f"{notes.EFFECTS}\nLess waiting.\n{notes.HOW}\nCodingStandards/update.sh\n"
                     f"{notes.AFTER}\nRestart the client.")
        self.release = dict(tagName="v1.3.0", isDraft=False, isPrerelease=False, body=self.body)
        self.prior = dict(tag_name="v1.2.1", body="Read this too.", draft=False, prerelease=False)
        self.sha = "a"*40

    def fake(self, *args):
        if args[:2] == ("gh", "release"):
            return json.dumps(self.release)
        if args[:2] == ("gh", "api"):
            if "--paginate" in args:
                return json.dumps([[], [self.prior]])
            return self.sha
        return {"remote": "git@github.com:acme/example.git", "rev-parse": "b"*40,
                "tag": "v1.2.1\nv1.3.0", "merge-base": "", "show": self.release["tagName"][1:] if args[-1][0]=="a" else "1.2.0"}[args[3]]

    def test_publication(self):
        with tempfile.TemporaryDirectory() as tmp:
            body, log = Path(tmp)/"notes", Path(tmp)/"checks"
            summary = "Tried on copies of 2 project(s): 4 promise(s) act at once, 1 after the task the update names, 0 silent."
            log.write_text("private diagnostics\n"+summary+"\n")
            body.write_text(self.body)
            for _ in range(2):
                out = io.StringIO()
                with contextlib.redirect_stdout(out):
                    notes.publish(body, log)
                self.assertEqual(out.getvalue().count(summary), 1)
                self.assertNotIn("private diagnostics", out.getvalue())
                body.write_text(out.getvalue())
            log.write_text("unverified")
            with self.assertRaises(ValueError):
                notes.publish(body, log)
            for section in (notes.HOW, notes.EFFECTS, notes.AFTER):
                with self.assertRaises(ValueError):
                    notes.guidance(self.body.replace(section, "## Missing"))

    def test_only_the_release_read(self):
        with patch.object(notes, "command", self.fake), contextlib.redirect_stdout(io.StringIO()) as out:
            notes.select("CodingStandards")
            self.assertIn("releases/tag/v1.2.1", out.getvalue())
            self.assertNotIn("releases/tag/v1.3.0", out.getvalue())
            self.assertIn(self.body, out.getvalue())
            self.assertIn("--release "+self.sha, out.getvalue())
            selection = out.getvalue().split("--release ")[-1].strip()
            self.assertIn(self.prior["body"], out.getvalue())
            notes.select("CodingStandards", selection)
            for record in (self.prior, self.release):
                with patch.dict(record, body=record["body"]+" changed"), self.assertRaises(ValueError):
                    notes.select("CodingStandards", selection)
            for key, value in (("isDraft", True), ("isPrerelease", True),
                               ("tagName", "v2.0.0"), ("tagName", "v1.1.0"), ("body", "")):
                with patch.dict(self.release, {key: value}), self.assertRaises(ValueError):
                    notes.select("CodingStandards", selection)
            with self.assertRaises(ValueError):
                notes.select("CodingStandards", "c"*40)


if __name__ == "__main__":
    unittest.main()
