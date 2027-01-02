"""Verify that splitting review requests preserves external checks and their ownership."""
import json
from pathlib import Path
import runpy
import unittest
from unittest.mock import patch


GATE = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                          "templates/review/lib/as-asked.py"))


class ExternalCriteria(unittest.TestCase):
    def setUp(self):
        self.parts = [json.dumps({"exit_criteria": [
            {"text": "Open. Close.", "verified_by": "manual: smoke"},
            {"text": "Scan. Save.", "deferred": {"why": "reader offline"}},
        ]})]

    def test_external_check_keeps_one_identity_across_review_batches(self):
        def reader(prompt, schema, *args, **kwargs):
            if "other" in schema["properties"]:
                return {"other": []}
            self.assertIn("receipt", prompt)
            items = json.loads(prompt.rsplit("Requests: ", 1)[1])
            return {"asked": [dict(thing=key, where="test record",
                                   state="deferred" if value == "Scan. Save." else "done")
                              for key, value in items.items()]}

        review = GATE["review"]
        with patch.dict(review.__globals__, model=reader, BATCH=2):
            rows = review(self.parts, "+change", ["receipt"])
        self.assertEqual([r["thing"] for r in rows[:3]], ["Open.", "Close.", "Scan. Save."])
        self.assertEqual(GATE["outstanding"](self.parts, rows), ([], 1))
        for invalid in (rows[1:], rows + [rows[2]], [dict(r, state="done") for r in rows],
                        [dict(rows[0], state="deferred"), *rows[1:]]):
            with self.assertRaises(SystemExit) as failure:
                GATE["outstanding"](self.parts, invalid)
            self.assertEqual(failure.exception.code, 1)
