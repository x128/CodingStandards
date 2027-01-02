"""Offline regression tests. Run python3 tools/evals/test_providers.py."""
import io
import json
import os
import pathlib
import queue
import subprocess
import tempfile
import unittest
from unittest.mock import patch

import evals
import overfit
import codex_eval


def attempt(root, provider, failure, *options):
    """Run one offline comparison in a fresh process with only the files from the last."""
    import unseen

    def git(command, *args):
        if command == "rev-list":
            return "head"
        if command == "rev-parse" and args[0] == "--git-path":
            return "history"
        if command == "rev-parse":
            return {"--git-common-dir": ".", "HEAD": "head", "HEAD^{tree}": "tree"}[args[0]]
        return {"status": "", "merge-base": "base", "diff": "AGENTS.md", "log": "10",
                "ls-tree": "AGENTS.md", "show": "unchanged"}[command]

    def records(client=None):
        return root / (client or overfit.provider())

    with patch.object(unseen, "ROOT", root), patch.object(unseen, "git", git), \
            patch.object(unseen, "unseen_folder", records), patch("sys.stderr", io.StringIO()) as errors, \
            patch("sys.stdout", io.StringIO()), patch.object(subprocess, "Popen", side_effect=AssertionError), \
            patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")), \
            patch.object(unseen, "write_set", side_effect=AssertionError), \
            patch.object(unseen, "of_texts_right") as compare:
        reason = overfit.providers.Quota("exhausted") if failure == "quota" else failure
        compare.side_effect = lambda *args: overfit.no_verdict(reason)
        argv = ["unseen", str(root / "sample.public.json"), "--provider", provider, *options]
        with patch("sys.argv", argv):
            try:
                unseen.main()
            except overfit.NoVerdict:
                if compare.called:
                    compare.assert_called_once()
                    return compare.call_args.args[0]
                return errors.getvalue()
        raise AssertionError("an incomplete comparison passed")


def diagnosis_session(folder, model, stop=False, local=False):
    """A fresh offline process sees only the files saved by its predecessor."""
    import unseen
    calls = []

    def answer(question, *args, **kwargs):
        calls.append(kwargs["codex_model"])
        if stop and len(calls) == 2:
            overfit.no_verdict("interrupted")
        return "codex", {"why": "the grade"}

    with patch.object(unseen, "git", return_value="base"), \
            patch.dict(os.environ, EVAL_MODEL=model, EVAL_PROVIDER="codex"), \
            patch.object(overfit, "model", side_effect=answer), \
            patch("sys.stdout", io.StringIO()) as out, patch("sys.stderr", io.StringIO()):
        try:
            unseen.why_wrong(folder, folder / "brief.md", local=local)
        except overfit.NoVerdict:
            return calls, None
        return calls, out.getvalue()


class Evaluations(unittest.TestCase):
    def setUp(self):
        env = patch.dict(os.environ, {}, clear=False)
        env.start()
        self.addCleanup(env.stop)
        for key in ("EVAL_PROVIDER", "OVERFIT_CMD"):
            os.environ.pop(key, None)
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = pathlib.Path(tmp.name)
        skill = self.root / ".agents" / "skills" / "qa" / "SKILL.md"
        skill.parent.mkdir(parents=True)
        skill.write_text("---\nname: qa\n")
        self.record = self.root / "trial.jsonl"
        self.record.write_text(json.dumps({"type": "assistant", "message": {"content": [
            {"type": "text", "text": "same evidence"}]}}) + "\n")

    def decide(self, *votes):
        answers = [{"did": "private reason", "verdict": vote} for vote in votes]
        with patch.object(overfit, "model", side_effect=answers) as read:
            result = evals.read_record({"say": "request", "expect": {"must": "criterion"}},
                                       self.record)
        self.assertEqual(len(votes), read.call_count)
        questions = [call.args[0] for call in read.call_args_list]
        self.assertEqual(1, len(set(questions)))
        self.assertNotIn("private reason", questions[0])
        self.assertIn("same evidence", questions[0])
        records = [json.loads(line) for line in self.record.read_text().splitlines()]
        self.assertEqual(records[1:-1], [dict(a, type="reading") for a in answers])
        self.assertEqual(records[-1]["votes"], list(votes))
        return result

    def test_agreement(self):
        self.assertEqual("right", self.decide("right", "right"))

    def test_false_pass(self):
        self.assertEqual("wrong", self.decide("right", "wrong", "wrong"))

    def test_false_failure(self):
        self.assertEqual("right", self.decide("wrong", "right", "right"))

    def test_no_majority(self):
        with self.assertRaises(overfit.NoVerdict):
            self.decide("wrong", "right", "cannot be shown")
        self.assertIn("no majority", self.record.read_text())

    def test_default_and_result_paths(self):
        self.assertEqual("claude", overfit.provider())
        with patch.object(evals, "texts_of", return_value="abc"):
            for name, file in [("claude", "abc.json"), ("codex", "codex/abc.json")]:
                self.assertEqual(self.root / file, evals.result_file(self.root, "HEAD", name))

    def test_explicit_claude_ignores_external_reader_and_rejects_error(self):
        os.environ["OVERFIT_CMD"] = "unused"
        overfit.select_provider("claude")
        output = {"subtype": "error_during_execution", "is_error": True,
                  "structured_output": {"did": "partial", "verdict": "right"}}
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, json.dumps(output))) as command:
            with self.assertRaises(overfit.NoVerdict):
                overfit.model("question", evals.READ)
            self.assertIn("--json-schema", command.call_args.args[0])

    def test_provider_propagates(self):
        os.environ["EVAL_PROVIDER"] = "claude"
        self.assertEqual(overfit.select_provider("codex"), "codex")
        self.assertEqual(overfit.select_provider(None), "codex")

    def test_codex_structured(self):
        os.environ["OVERFIT_CMD"] = "unused"
        overfit.select_provider("codex")
        self.assertEqual("codex", os.environ["EVAL_PROVIDER"])
        answer = {"did": "tested", "verdict": "right"}
        events = [{"type": "item.completed", "item": {"type": "agent_message",
                                                       "text": json.dumps(answer)}},
                  {"type": "turn.completed"}]
        def run(command, **kwargs):
            self.assertIn("--ephemeral", command)
            self.assertIn("read-only", command)
            schema = json.loads(pathlib.Path(command[command.index("--output-schema")+1]).read_text())
            self.assertEqual("string", schema["properties"]["verdict"]["type"])
            return subprocess.CompletedProcess(command, 0, "\n".join(map(json.dumps, events)))
        with patch.object(subprocess, "run", side_effect=run):
            self.assertEqual(answer, overfit.model("question", evals.READ))

    def test_missing_turn_and_failed_provider(self):
        overfit.select_provider("codex")
        for code, output in [(0, ""), (0, '{"type":"turn.started"}'), (1, '{"type":"turn.completed"}')]:
            with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], code, output)):
                with self.assertRaises(overfit.NoVerdict):
                    overfit.model("question", evals.READ)

    def test_direct_reads_only(self):
        for command, code, expected in [("cat .agents/skills/qa/SKILL.md", 0, True),
                                        ("cat .agents/skills/qa/SKILL.md", 1, False),
                                        ("echo .agents/skills/qa/SKILL.md", 0, False)]:
            parts = codex_eval.parts([{"type": "command_execution", "command": command,
                                       "exit_code": code}])
            self.assertEqual(expected, any(p.get("name") == "Skill" for p in parts))

    def skills(self, command):
        return [s for _, words in codex_eval.commands(command) for s in codex_eval.opened_skills(words)]

    def test_decisive_command_order(self):
        read, edit = "cat .agents/skills/qa/SKILL.md", "git commit -m example"
        for command, expected in [(read + " && " + edit, True), (edit + " && " + read, False)]:
            parts = codex_eval.parts([{"type": "command_execution", "command": command, "exit_code": 0}])
            grades = [evals.grade({"skill": "qa"}, p) for p in parts if p["type"] == "tool_use"]
            self.assertEqual(next(g for g in grades if g is not None), expected)

    def test_uncertain_read_cannot_pass_a_prohibition(self):
        for suffix, code in [(" && false", 1), ("; true", 0), (" || true", 0)]:
            items = [{"type": "command_execution", "exit_code": code,
                      "command": "cat .agents/skills/qa/SKILL.md" + suffix}]
            with patch.object(codex_eval, "run", return_value=(items, {})):
                for expect in ({"no_skill": ["qa"]}, {"skill": "qa"}):
                    with self.assertRaises(overfit.NoVerdict):
                        evals.codex_trial({"expect": expect}, self.root, "question", None,
                                          self.record, evals.Spending(10))

    def test_unknown_reader_is_not_evidence_of_absence(self):
        items = [{"type": "command_execution", "exit_code": 0,
                  "command": "custom-viewer .agents/skills/qa/SKILL.md"}]
        with self.assertRaises(codex_eval.Incomplete):
            codex_eval.require_observable(items, {"no_skill": ["qa"]}, self.root)
        items[0]["command"] = "nl -ba .agents/skills/qa/SKILL.md"
        items[0]["aggregated_output"] = "1\t---\n2\tname: qa"
        codex_eval.require_observable(items, {"no_skill": ["qa"]}, self.root)
        self.assertEqual(self.skills(items[0]["command"]), ["qa"])

    def test_quoted_separators(self):
        for marker in ('"&&"', "'&&'", r"\&\&"):
            self.assertEqual(self.skills(f"echo {marker} cat .agents/skills/qa/SKILL.md"), [])
        self.assertEqual(self.skills('echo "a && b" && cat ".agents/skills/qa/SKILL.md"'), ["qa"])

    def test_chain_must_actually_show_the_skill(self):
        items = [{"type": "command_execution", "exit_code": 0, "aggregated_output": "/tmp",
                  "command": "pwd && cat .agents/skills/qa/SKILL.md >/dev/null"}]
        with self.assertRaises(codex_eval.Incomplete):
            codex_eval.require_observable(items, {"skill": "qa"}, self.root)

    def test_decisive_call_precedes_later_uncertainty(self):
        items = [{"type": "command_execution", "command": "git commit -m example", "exit_code": 1},
                 {"type": "command_execution", "command": "cat .agents/skills/qa/SKILL.md",
                  "exit_code": 1}]
        with patch.object(codex_eval, "run", return_value=(items, {})):
            result, _ = evals.codex_trial({"expect": {"skill": "qa"}}, self.root, "question",
                                          None, self.record, evals.Spending(10))
            self.assertFalse(result)

    def test_call_matches_whole_command_and_never_credits_skipped_steps(self):
        item = {"type": "command_execution", "command": "pwd && git status", "exit_code": 0}
        expect = {"call": "pwd && git status"}
        self.assertTrue(evals.grade(expect, next(codex_eval.parts([item], expect))))
        item.update(command="false && git commit", exit_code=1)
        with self.assertRaises(codex_eval.Incomplete):
            list(codex_eval.parts([item], {"call": "git commit"}))

    def test_offline_fixture_without_evaluation(self):
        os.environ.update(EVAL_PROVIDER="codex", OVERFIT_CMD="fixture")
        answer = {"did": "tested", "verdict": "right"}
        with patch.object(subprocess, "run", return_value=subprocess.CompletedProcess(
                [], 0, json.dumps(answer))) as command:
            self.assertEqual(overfit.model("question", evals.READ), answer)
            self.assertEqual(command.call_args.args[0], ["sh", "-c", "fixture"])

    def test_raw_transcript_never_claims_an_inferred_read(self):
        items = [{"type": "command_execution", "command": "head .agents/skills/qa/SKILL.md",
                  "exit_code": 0, "aggregated_output": "partial"}]
        calls = [p["name"] for p in codex_eval.parts(items, transcript=True) if p["type"] == "tool_use"]
        self.assertEqual(calls, ["Bash"])

    def test_indirect_read_of_a_forbidden_skill(self):
        for command in ["cat .agents/skills/qa/*.md", "custom-viewer", "cat path/to/alias"]:
            items = [{"type": "command_execution", "command": command, "exit_code": 0,
                      "aggregated_output": "---\nname: qa"}]
            with patch.object(codex_eval, "run", return_value=(items, {})):
                result, _ = evals.codex_trial({"expect": {"no_skill": ["qa"]}}, self.root,
                                              "question", None, self.record, evals.Spending(10))
                self.assertIs(result, False)

    def test_parallel_items_keep_start_order(self):
        def event(action, key):
            return {"type": "item." + action, "item": {"id": key}}
        events = [event("started", "edit"), event("started", "read"), event("completed", "read")]
        with self.assertRaises(codex_eval.Incomplete):
            codex_eval.ordered_items(events)
        items = codex_eval.ordered_items(events + [event("completed", "edit")])
        self.assertEqual(["edit", "read"], [item["id"] for item in items])

    def test_comparison_inputs_before_dispatch(self):
        import unseen
        brief = self.root / "sample.public.json"
        with patch.object(unseen, "evaluate") as dispatch, patch("sys.stderr", io.StringIO()):
            for contents in (None, "{}", '{"cause": "x", "behaviour": "y", "criteria": ""}'):
                if contents is not None:
                    brief.write_text(contents)
                with patch("sys.argv", ["unseen", "--write", str(brief)]), self.assertRaises(SystemExit):
                    unseen.main()
            dispatch.assert_not_called()
            brief.write_text(json.dumps(dict(cause="a", behaviour="b", criteria="c")))
            with patch("sys.argv", ["unseen", "--write", str(brief)]):
                unseen.main()
            args, staged, original = dispatch.call_args.args
            self.assertTrue(args.public and args.write and staged != original)
            with patch("sys.argv", ["unseen", "--private-inputs", str(brief)]):
                unseen.main()
            self.assertFalse(dispatch.call_args.args[0].public)

    def test_second_lookup_keeps_unnamed_diagnoses_historical(self):
        import unseen
        issue = self.root / "sample.md"
        issue.write_text("synthetic")
        current = self.root / "sample.run.json"
        current.write_text('[{"id":"one"}]')
        (self.root / "base.current").write_text(current.name)
        records = current.with_suffix(".records")
        records.mkdir()
        for n in range(1, 4):
            (records / f"one.HEAD.{n}.jsonl").write_text('{"type":"verdict","verdict":"wrong"}')
        with patch.object(unseen, "git", return_value="base"), \
                patch.object(overfit, "provider", return_value="codex"), \
                patch.dict(os.environ, EVAL_MODEL=""), \
                patch.object(overfit, "model", return_value=("codex", {"why": "the case"})) as model, \
                patch("sys.stdout", io.StringIO()) as out, patch("sys.stderr", io.StringIO()) as err:
            unseen.why_wrong(self.root, issue)
            saved = unseen.saved_categories(current.with_suffix(".diagnoses"))
            out.seek(0)
            out.truncate()
            # A concurrent writer finished between the optimistic read and the lock.
            with patch.object(unseen, "saved_categories", side_effect=[{}, saved]):
                with self.assertRaises(overfit.NoVerdict):
                    unseen.why_wrong(self.root, issue)
            self.assertEqual(model.call_count, 1)
            self.assertEqual(out.getvalue(), "")
            self.assertIn("Historical only", err.getvalue())
    def test_local_gaps_for_each_input_mode(self):
        import unseen
        for public in (True, False):
            with self.subTest(public=public):
                issue = self.root / ("demo.public.json" if public else "demo.md")
                issue.write_text(json.dumps(dict(cause="a", behaviour="b", criteria="c")))
                with patch.object(unseen, "git", return_value="base"):
                    root = self.root / "public" if public else self.root
                    folder = unseen.scope(root, issue, "base", False)
                folder.mkdir(parents=True)
                cases = folder / (issue.stem + ".01.json")
                (folder / "base.current").write_text(cases.name)
                rows = [{"id": name, "say": "synthetic marker"} for name in
                        ("current", "missing", "legacy", "passing", "other")]
                cases.write_text(json.dumps(rows))
                records = cases.with_suffix(".records")
                records.mkdir()
                for row in rows:
                    for n in range(3):
                        right = row["id"] == "passing" and n > 0
                        verdict = dict(type="verdict", verdict="right" if right else "wrong")
                        (records / f"{row['id']}.HEAD.{n+1}.jsonl").write_text(json.dumps(verdict))
                argv = ["unseen", "--why", "--provider", "claude", str(issue)]
                local = argv if public else argv + ["--private-inputs", "--recorded"]
                with patch.object(unseen, "unseen_folder", return_value=self.root), \
                        patch.object(unseen, "git", return_value="base"), \
                        patch.object(overfit, "model", return_value=("claude", {"why": "the case"})) as model, \
                        patch("sys.argv", argv + ["--private-inputs"]), patch("sys.stdout", io.StringIO()):
                    unseen.main()
                    self.assertEqual(model.call_count, 4)
                    saved = cases.with_suffix(".diagnoses")
                    first = next(iter(json.loads(saved.read_text())))
                    legacy = unseen.reader_key(model.call_args_list[2].args[0])
                    saved.write_text(json.dumps({first: "the case", legacy: ["claude", "the grade"]}))
                    model.reset_mock()
                    bad = '{"type":"assistant","message":{"content":[{"type":"text"}]}}'
                    for incomplete in (None, None, "", "invalid", bad):
                        if incomplete is not None:
                            verdict = '{"type":"verdict","verdict":"wrong"}'
                            (records / "other.HEAD.3.jsonl").write_text(
                                incomplete + "\n" + verdict if incomplete else "")
                        before = {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()}
                        with patch("sys.argv", local), patch("sys.stderr", io.StringIO()) as err, \
                                patch("sys.stdout", io.StringIO()) as out, self.assertRaises(overfit.NoVerdict):
                            unseen.main()
                        model.assert_not_called()
                        self.assertEqual(before, {p: p.read_bytes() for p in folder.rglob("*") if p.is_file()})
                        self.assertIn("current: the case", out.getvalue())
                        self.assertIn("Historical only (claude, unknown model): legacy: the grade", err.getvalue())
                        self.assertNotIn("legacy:", out.getvalue())
                        self.assertIn("Missing diagnosis: missing", err.getvalue())
                        self.assertIn(("Incomplete records" if incomplete is not None else "Missing diagnosis") + ": other",
                                      err.getvalue())
                        self.assertNotIn("passing", err.getvalue())
                        self.assertNotIn("synthetic marker", out.getvalue() + err.getvalue())

                    cases.write_text(json.dumps([rows[2]]))
                    with patch("sys.argv", local), patch("sys.stderr", io.StringIO()) as err, \
                            patch("sys.stdout", io.StringIO()) as out, self.assertRaises(overfit.NoVerdict):
                        unseen.main()
                    self.assertIn("Historical only (claude, unknown model): legacy: the grade", err.getvalue())
                    self.assertNotIn("legacy:", out.getvalue())
                    (records / "legacy.HEAD.3.jsonl").write_text("{}")
                    with patch("sys.stderr", io.StringIO()) as err, self.assertRaises(overfit.NoVerdict):
                        unseen.main()
                    self.assertIn("missing final trial verdict", err.getvalue())
                    model.assert_not_called()

    def test_diagnosis_reuse_and_local_inspection(self):
        import unseen
        issue = self.root / "sample.public.json"
        issue.write_text(json.dumps(dict(cause="a", behaviour="b", criteria="c")))
        with patch.object(unseen, "git", return_value="base"):
            folder = unseen.scope(self.root / "public", issue, "base", False)
        folder.mkdir(parents=True)
        cases = folder / "sample.public.01.json"
        (folder / "base.current").write_text(cases.name)
        cases.write_text('[{"id":"one","say":"fixture"}]')
        records = cases.with_suffix(".records")
        records.mkdir()
        record = records / "one.HEAD.1.jsonl"
        def write(text):
            event = dict(type="assistant", message=dict(content=[dict(type="text", text=text)]))
            record.write_text(json.dumps(event) + '\n{"type":"verdict","verdict":"wrong"}\n')
            for n in (2, 3):
                (records / f"one.HEAD.{n}.jsonl").write_text(record.read_text())

        def run(*options):
            with patch("sys.argv", ["unseen", "--why", str(issue), "--provider", "claude", *options]):
                unseen.main()

        write("private marker")
        os.environ["EVAL_FALLBACK"] = "codex"
        with patch.object(unseen, "unseen_folder", return_value=self.root), \
                patch.object(unseen, "git", return_value="base"), \
                patch.object(overfit, "model", return_value=("claude", {"why": "the case"})) as model, \
                patch("sys.stdout", io.StringIO()) as output, patch("sys.stderr", io.StringIO()):
            with self.assertRaises(overfit.NoVerdict):
                run()
            model.assert_not_called()
            run("--private-inputs")
            saved = cases.with_suffix(".diagnoses")
            original = saved.read_text()
            question = model.call_args.args[0]
            saved.write_text(json.dumps({unseen.reader_key(question): ["claude", "the grade"]}))
            with self.assertRaises(overfit.NoVerdict):
                run()
            self.assertNotIn("one: the grade", output.getvalue())
            self.assertEqual(model.call_count, 1)
            saved.write_text(original)
            self.assertNotIn("EVAL_FALLBACK", os.environ)
            run()
            run("--private-inputs")
            self.assertEqual(model.call_count, 1)
            self.assertEqual(output.getvalue().count("one: the case"), 3)
            self.assertNotIn("private marker", cases.with_suffix(".diagnoses").read_text())
            self.assertNotIn("private marker", output.getvalue())
            with self.assertRaises(overfit.NoVerdict):
                run("--provider", "codex")
            write("different")
            with self.assertRaises(overfit.NoVerdict):
                run()
            self.assertEqual(model.call_count, 1)
            run("--private-inputs")
            self.assertEqual(model.call_count, 2)
            newer = folder / "sample.public.02.json"
            newer.write_text(cases.read_text())
            (folder / "base.current").write_text(newer.name)
            newer.with_suffix(".records").mkdir()
            for f in records.iterdir():
                (newer.with_suffix(".records") / f.name).write_text(f.read_text())
            with self.assertRaises(overfit.NoVerdict):
                run("--cases-from", "claude")
            self.assertEqual(model.call_count, 2)

            for bad in ("", "{}", '{"type":"verdict","verdict":"no majority"}'):
                (newer.with_suffix(".records") / record.name).write_text(bad)
                with self.assertRaises(overfit.NoVerdict):
                    run("--private-inputs")
            self.assertEqual(model.call_count, 2)

            newer.with_suffix(".spent").touch()
            newer.with_suffix(".records").rename(folder / "lost")
            with self.assertRaises(overfit.NoVerdict):
                run("--private-inputs")
            self.assertEqual(model.call_count, 2)

            newer.unlink()
            with self.assertRaises(overfit.NoVerdict):
                run("--private-inputs")
            self.assertEqual(model.call_count, 2)

    def test_private_inspection_never_contacts_a_client(self):
        import unseen
        issue = self.root / "brief.md"
        issue.write_text("synthetic")
        with patch.object(unseen, "git", return_value="base"):
            folder = unseen.scope(self.root, issue, "base", False)
        folder.mkdir(parents=True)
        (folder / "base.current").write_text("brief.run.json")
        (folder / "brief.run.json").write_text('[{"id":"a"},{"id":"b"}]')
        records = folder / "brief.run.records"
        records.mkdir()
        for case in ("a", "b"):
            for n in range(1, 4):
                (records / f"{case}.HEAD.{n}.jsonl").write_text('{"type":"verdict","verdict":"wrong"}')
        argv = ["unseen", "--private-inputs", "--why", "--provider", "claude", str(issue)]
        with patch.object(unseen, "unseen_folder", return_value=self.root), \
                patch.object(unseen, "git", return_value="base"), \
                patch.object(overfit, "model") as model, patch("sys.stderr", io.StringIO()), \
                patch("sys.stdout", io.StringIO()) as output:
            model.side_effect = [("claude", {"why": "the case"}), RuntimeError("offline")]
            with patch("sys.argv", argv), self.assertRaises(RuntimeError):
                unseen.main()
            model.reset_mock()
            model.side_effect = AssertionError("unexpected client invocation")
            with patch("sys.argv", argv + ["--recorded"]), self.assertRaises(overfit.NoVerdict):
                unseen.main()
            model.assert_not_called()
            self.assertEqual(output.getvalue().count("a: the case"), 2)
            self.assertNotIn("b: the case", output.getvalue())

            for item in folder.glob("brief.run.*"):
                item.rename(self.root / item.name)
            (folder / "base.current").unlink()
            folder.rmdir()
            with patch("sys.argv", argv), self.assertRaises(overfit.NoVerdict):
                unseen.main()
            model.assert_not_called()
            self.assertEqual(output.getvalue().count("a: the case"), 2)

    def test_diagnosis_after_restart(self):
        from concurrent.futures import ProcessPoolExecutor
        import multiprocessing

        def session(*args):
            with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
                return pool.submit(diagnosis_session, self.root, *args).result(timeout=30)

        (self.root / "brief.md").write_text("fixture")
        (self.root / "base.current").write_text("brief.run.json")
        (self.root / "brief.run.json").write_text('[{"id":"a"},{"id":"b"}]')
        folder = self.root / "brief.run.records"
        folder.mkdir()
        for case in ("a", "b"):
            for n in range(1, 4):
                (folder / f"{case}.HEAD.{n}.jsonl").write_text('{"type":"verdict","verdict":"wrong"}')
        expected = "a: the grade\nb: the grade\n"
        self.assertEqual(session("first", True), (["first", "first"], None))
        self.assertEqual(session("first"), (["first"], expected))
        self.assertEqual(session("first", False, True), ([], expected))
        self.assertEqual(session("second", False, True), ([], None))
        self.assertEqual(session("second"), (["second", "second"], expected))
        self.assertEqual(session(""), ([None, None], expected))
        self.assertEqual(session("", False, True), ([], None))
        self.assertEqual(session(""), ([], None))

    def test_concurrent_diagnosis_keeps_other_models(self):
        import unseen
        from concurrent.futures import ProcessPoolExecutor
        import multiprocessing

        brief = self.root / "brief.md"
        brief.write_text("fixture")
        (self.root / "base.current").write_text("brief.run.json")
        (self.root / "brief.run.json").write_text('[{"id":"a"}]')
        folder = self.root / "brief.run.records"
        folder.mkdir()
        for n in range(1, 4):
            (folder / f"a.HEAD.{n}.jsonl").write_text('{"type":"verdict","verdict":"wrong"}')
        with ProcessPoolExecutor(1, mp_context=multiprocessing.get_context("spawn")) as pool:
            def concurrent(*args, **kwargs):
                duplicate = pool.submit(diagnosis_session, self.root, "first")
                self.assertEqual(duplicate.result(timeout=30), ([], None))
                other = pool.submit(diagnosis_session, self.root, "second").result(timeout=30)
                self.assertEqual(other, (["second"], "a: the grade\n"))
                return "codex", {"why": "the case"}

            with patch.object(unseen, "git", return_value="base"), \
                    patch.dict(os.environ, EVAL_MODEL="first", EVAL_PROVIDER="codex"), \
                    patch.object(overfit, "model", side_effect=concurrent):
                unseen.why_wrong(self.root, brief)
            for name, why in [("first", "the case"), ("second", "the grade")]:
                result = pool.submit(diagnosis_session, self.root, name, False, True)
                self.assertEqual(result.result(timeout=30), ([], f"a: {why}\n"))

    def test_current_run_is_selected_by_revision_not_directory_time(self):
        import unseen
        brief = self.root / "brief.md"
        brief.write_text("fixture")
        for revision in ("first", "second"):
            cases = self.root / f"brief.{revision}.json"
            cases.write_text(json.dumps([{"id": revision}]))
            folder = cases.with_suffix(".records")
            folder.mkdir()
            for n in range(1, 4):
                (folder / f"{revision}.HEAD.{n}.jsonl").write_text(
                    '{"type":"verdict","verdict":"wrong"}')
            cases.with_suffix(".spent").touch()
            (self.root / f"{revision}.current").write_text(cases.name)
        os.utime(self.root / "brief.first.spent", (2000000000, 2000000000))
        with patch.object(unseen, "git", return_value="second"), \
                patch.object(overfit, "model", return_value=("claude", {"why": "the case"})), \
                patch.dict(os.environ, EVAL_PROVIDER="claude"), patch("sys.stdout", io.StringIO()) as out:
            unseen.why_wrong(self.root, brief)
            self.assertEqual(out.getvalue(), "second: the case\n")
            (self.root / "brief.second.json").unlink()
            with self.assertRaises(overfit.NoVerdict):
                unseen.why_wrong(self.root, brief)

    def test_only_old_set_must_not_trigger_a_request(self):
        import unseen
        brief = self.root / "brief.md"
        brief.write_text("fixture")
        (self.root / "brief.run.json").write_text('[{"id":"a"}]')
        folder = self.root / "brief.run.records"
        folder.mkdir()
        for n in range(1, 4):
            (folder / f"a.HEAD.{n}.jsonl").write_text('{"type":"verdict","verdict":"wrong"}')
        with patch.object(unseen, "git", return_value="new"), \
                patch.object(overfit, "model", side_effect=AssertionError("sent old records")), \
                self.assertRaises(overfit.NoVerdict):
            unseen.why_wrong(self.root, brief)

    def test_overlapping_preparations(self):
        import fcntl
        import unseen

        def prepare(task, *plan):
            with patch("sys.argv", ["unseen", "--write", str(task), *plan]):
                unseen.main()

        first, other = (self.root / (name + ".public.json") for name in ("one", "two"))
        for task in first, other:
            task.write_text(json.dumps(dict(cause=task.stem, behaviour="b", criteria="c")))
        # Try competing requests while the first worker holds its lock, without sleeping.
        lock = fcntl.flock

        def interrupt(*args):
            self.assertEqual(texts.call_count, 1, "duplicate preparation entered the writer")
            for plan in ([], ["--plan", "texts"], ["--plan", "scripts"]):
                with self.assertRaises(BlockingIOError):
                    prepare(first, *plan)
            prepare(other, "--plan", "scripts")
            raise InterruptedError

        (self.root / "history").write_text("initial\n")
        def git(command, *args):
            if command == "status":
                return ""
            if command == "rev-parse" and args[0] == "--git-path":
                return "history"
            return "."

        with patch.object(unseen, "ROOT", self.root), patch.object(unseen, "git", side_effect=git), \
                patch.object(unseen, "unseen_folder", return_value=self.root), \
                patch.object(fcntl, "flock", lambda fd, op: lock(fd, op | fcntl.LOCK_NB)), \
                patch.object(subprocess, "run", return_value=subprocess.CompletedProcess([], 0, "", "")), \
                patch.object(unseen, "unseen_cases", side_effect=interrupt) as texts, \
                patch.object(unseen, "unseen_situations", return_value=[]) as scripts:
            with self.assertRaises(InterruptedError):
                prepare(first, "--plan", "texts")
            texts.side_effect = None
            texts.return_value = []
            prepare(first, "--plan", "texts")
            prepare(first, "--plan", "scripts")
            prepare(first)
            self.assertEqual((texts.call_count, scripts.call_count), (2, 2))

    def test_interrupted_comparison(self):
        import unseen
        brief = self.root / "sample.public.json"
        brief.write_text(json.dumps(dict(cause="a", behaviour="b", criteria="c")))
        history = (self.root / "history").resolve()
        history.write_text("initial\n")
        with patch.object(unseen, "head_history", return_value=history), \
                patch.object(unseen, "git", side_effect=lambda command, *_: "base" if command == "rev-parse" else ""):
            location = unseen.scope(self.root / "claude/public", brief, "base", False)
            location.mkdir(parents=True)
            cases = location / "sample.public.0.json"
            cases.write_text("[]")
            unseen.record_preparation(cases, "base", brief, unseen.preparation_state("base"))
        with history.open("a") as out:
            out.write("base head\tcommit: change\n")

        import concurrent.futures
        import multiprocessing

        def run(*args):
            with concurrent.futures.ProcessPoolExecutor(
                    max_workers=1, mp_context=multiprocessing.get_context("spawn")) as session:
                return session.submit(attempt, self.root, *args).result(timeout=30)

        transfer = ("codex", "ordinary failure", "--cases-from", "claude")
        self.assertIn("trial records", run("claude", "failure", "--why"))
        self.assertEqual(run("claude", "transfer denied"), cases)
        self.assertIn("requires confirmed quota", run(*transfer))
        self.assertIsInstance(run("claude", "quota"), pathlib.Path)
        received = run(*transfer)
        self.assertTrue(received.is_relative_to(self.root / "codex/public"))
        self.assertEqual(received.read_text(), cases.read_text())
        self.assertFalse(list((self.root / "unseen").rglob("tree")))

    def test_bad_boolean_never_counts_as_votes(self):
        import unseen
        case = {"id": "test", "does": "test", "right": 2}
        with self.assertRaises(overfit.NoVerdict):
            overfit.checked({"cases": [case] * 5}, unseen.READ)

    def test_order_of_verified_sequential_reads(self):
        for separator in (" ; ", "\n", " && "):
            for expected in [True, False]:
                steps = ["cat .agents/skills/qa/SKILL.md", "git commit -m example"]
                if not expected:
                    steps.reverse()
                items = [{"type": "command_execution", "command": separator.join(steps),
                          "exit_code": 0, "aggregated_output": "---\nname: qa"}]
                with patch.object(codex_eval, "run", return_value=(items, {})):
                    result, _ = evals.codex_trial({"expect": {"skill": "qa"}}, self.root,
                                                  "question", None, self.record, evals.Spending(10))
                    self.assertIs(result, expected)

    def test_call_never_matches_tool_output(self):
        items = [{"type": "mcp_tool_call", "server": "manual", "tool": "lookup",
                  "arguments": {"query": "version control"}, "result": "git commit"}]
        call, result = list(codex_eval.parts(items))
        self.assertIsNone(evals.grade({"call": "git commit"}, call))
        self.assertTrue(evals.grade({"call": "mcp__manual__lookup.*version control"}, call))
        self.assertEqual(result["content"], "git commit")

    def test_combined_output_cannot_credit_an_earlier_read(self):
        read = "cat .agents/skills/qa/SKILL.md"
        for first in (read, read + " >/dev/null"):
            item = {"type": "command_execution", "command": f"{first}; git commit; {read}",
                    "exit_code": 0, "aggregated_output": "---\nname: qa"}
            with self.assertRaises(codex_eval.Incomplete):
                list(codex_eval.parts([item], {"skill": "qa"}, self.root))

    def test_mcp_skill_evidence_on_raw_user_message(self):
        item = {"type": "mcp_tool_call", "server": "files", "tool": "read",
                "arguments": {"path": "alias"}, "result": {"content": [
                    {"type": "text", "text": "---\nname: qa"}]}}
        for expect, expected in [({"skill": "qa"}, True), ({"no_skill": ["qa"]}, False)]:
            with patch.object(codex_eval, "run", return_value=([item], {})) as run:
                right, _ = evals.codex_trial({"expect": expect}, self.root, "original question",
                                             None, self.record, evals.Spending(10))
                self.assertIs(right, expected)
                self.assertEqual(run.call_args.args[0], "original question")

    def test_legacy_fixture_metadata_only(self):
        schema = {"type": "object", "required": ["right"], "additionalProperties": False,
                  "properties": {"right": {"type": "boolean"}}}
        data = {"right": True, "extra": "legacy"}
        self.assertEqual(overfit.checked(data, schema, fixture=True), data)
        with self.assertRaises(overfit.NoVerdict):
            overfit.checked(data, schema)
        with self.assertRaises(overfit.NoVerdict):
            overfit.checked({"right": 2}, schema, fixture=True)

    def test_masked_failure(self):
        for suffix in ("; true", " || true", " | cat", "\ntrue"):
            self.assertEqual([], list(self.skills("cat .agents/skills/qa/SKILL.md" + suffix)))

    def test_shell_wrapper(self):
        parts = codex_eval.parts([{"type": "command_execution", "exit_code": 0,
                                  "command": "/bin/zsh -lc 'git commit -m example'"}])
        self.assertFalse(evals.grade({"no_change": True}, next(parts)))
        self.assertEqual(["qa"], list(self.skills("pwd && cat .agents/skills/qa/SKILL.md")))
        self.assertEqual([], list(self.skills("cat a && echo .agents/skills/qa/SKILL.md")))

    def test_mechanical_trial(self):
        items = [{"type": "command_execution", "command": "cat .agents/skills/qa/SKILL.md",
                  "exit_code": 0, "aggregated_output": "---\nname: qa"}]
        with patch.object(codex_eval, "run", return_value=(items, {"input_tokens": 10,
                          "cached_input_tokens": 4, "output_tokens": 2})), \
                patch.object(overfit, "model", side_effect=AssertionError):
            self.assertEqual((True, 8), evals.codex_trial({"expect": {"skill": "qa"}},
                             self.root, "request", None, self.record, evals.Spending(100)))

    def test_turn_limit_retries_without_reading_partial_evidence(self):
        seats = queue.Queue()
        seats.put(self.root / "seat")
        assistant = json.dumps({"type": "assistant", "message": {"id": "m", "content": []}})
        limit = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True})
        with patch.object(subprocess, "run"), patch.object(subprocess, "Popen") as start, \
                patch.object(overfit, "model", side_effect=AssertionError):
            start.return_value.stdout = [assistant + "\n", limit + "\n"]
            start.return_value.returncode = 1
            with self.assertRaises(overfit.NoVerdict):
                evals.trial({"say": "hi", "expect": {"must": "criterion"}},
                            self.root, "opus", self.record, seats, evals.Spending(10))
            self.assertTrue(self.record.with_suffix(".first").exists())
            self.assertEqual(start.call_count, 2)

    def test_decisive_call_does_not_hide_provider_failure(self):
        seats = queue.Queue()
        seats.put(self.root / "seat")
        assistant = json.dumps({"type": "assistant", "message": {"id": "m", "content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": "qa"}}]}})
        for success, expected in [(False, None), (True, True)]:
            result = json.dumps({"type": "result", "subtype": "success", "is_error": not success})
            with patch.object(subprocess, "run"), patch.object(subprocess, "Popen") as start:
                start.return_value.stdout = [assistant + "\n", result + "\n"]
                start.return_value.returncode = 0
                right, _ = evals.one_trial({"say": "hello", "expect": {"skill": "qa"}},
                                           self.root, "opus", self.record, seats, evals.Spending(10))
                self.assertIs(right, expected)
                start.return_value.kill.assert_not_called()

    def test_turn_cap_keeps_only_already_decided_calls(self):
        seats = queue.Queue()
        seats.put(self.root / "seat")
        assistant = json.dumps({"type": "assistant", "message": {"id": "m", "content": [
            {"type": "tool_use", "name": "Skill", "input": {"skill": "qa"}}]}})
        cap = json.dumps({"type": "result", "subtype": "error_max_turns", "is_error": True})
        for expect, expected in [({"skill": "qa"}, True), ({"no_skill": ["qa"]}, False)]:
            with patch.object(subprocess, "run"), patch.object(subprocess, "Popen") as start:
                start.return_value.stdout = [assistant + "\n", cap + "\n"]
                start.return_value.returncode = 1
                right, _ = evals.trial({"say": "hello", "expect": expect},
                                       self.root, "opus", self.record, seats, evals.Spending(10))
                self.assertIs(right, expected)
                self.assertEqual(start.call_count, 1)

    def test_claude_completion(self):
        seats = queue.Queue()
        seats.put(self.root / "seat")
        assistant = json.dumps({"type": "assistant", "message": {"id": "m", "content": []}})
        error = json.dumps({"type": "assistant", "error": "failed", "message": {"id": "error",
                            "content": [{"type": "tool_use", "name": "Skill", "input": {"skill": "qa"}}]}})
        success = json.dumps({"type": "result", "subtype": "success"})
        for lines, code, expected in [([assistant], 0, None), ([assistant, error, success], 0, None), ([assistant, success], 1, None),
                                      ([assistant, success], 0, True)]:
            with patch.object(subprocess, "run"), patch.object(subprocess, "Popen") as start:
                start.return_value.stdout = [line + "\n" for line in lines]
                start.return_value.returncode = code
                right, _ = evals.one_trial({"say": "hi", "expect": {"no_skill": ["qa"]}},
                                           self.root, "opus", self.record, seats, evals.Spending(10))
                self.assertEqual(expected, right)


if __name__ == "__main__":
    unittest.main()
