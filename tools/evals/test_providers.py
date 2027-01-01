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
