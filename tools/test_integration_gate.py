"""Integration receipts in a disposable repository with offline publication."""
import concurrent.futures
import hashlib
import json
import os
import runpy
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class SkillPreflight(unittest.TestCase):
    def test_candidate_qa_matchers(self):
        check = runpy.run_path(str(Path(__file__).with_name("preflight.py")))["qa_gate"]
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            skill = root / ".agents/skills/qa/SKILL.md"
            skill.parent.mkdir(parents=True)
            header = "---\nhooks:\n    PreToolUse:\n      # gate\n"
            valid = '      - matcher: "^(Workflow|Agent|Task|mcp__Claude_Code_iOS_Simulator__.*)$"\n'
            gate = """'"$CLAUDE_PROJECT_DIR"/CodingStandards/templates/review/lib/e2e-gate.sh check'"""
            command = f"        hooks:\n          - type: command\n            command: {gate}\n"
            valid += command
            skill.write_text(header + valid + "---\n")
            check(root)
            for bad in (
                header.replace("hooks:", "disabled_hooks:") + valid,
                header + valid.replace(gate, "echo " + gate),
                header + valid.replace(gate, "./e2e-gate.sh check"),
                header + valid.replace("type: command", "type: prompt"),
                header + valid.replace("hooks:", "disabled_hooks:"),
                header + valid + '      - {matcher: "Task", hooks: [{type: command, command: ' + gate + '}]}\n',
            ):
                with self.subTest(header=bad), self.assertRaises(ValueError):
                    skill.write_text(bad + "---\n")
                    check(root)
            skill.write_text(header + valid + "      - matcher: 'Task'\n" + command + "---\n")
            with self.assertRaisesRegex(ValueError, "blocks TaskList"):
                check(root)
            other = "      - matcher: 'Task'\n" + command.replace("e2e-gate", "other")
            skill.write_text(header + valid + other + "---\n")
            check(root)
            skill.write_text(header + valid.replace("Task|", "") + other + "---\n" + valid)
            with self.assertRaisesRegex(ValueError, "missed Task"):
                check(root)


class SourcedAssertions(unittest.TestCase):
    def test_assigned_command_with_variable_directory_and_filename(self):
        self.observe('dir=/bin; file=sh; A="a b" B=1 "$dir/$file" -c true; holds done')
        # Without quotes a leading field can still invoke the source builtin.
        with self.assertRaises(ValueError):
            self.observe('dir="source "; file=dev/null; A="a b" B=1 $dir/$file; holds done')

    def test_byte_count_is_not_a_command_string(self):
        import integration_gate as gate
        self.assertFalse(gate.ambiguous_tail('echo "size $(wc -c <"$file") bytes"'))
        for line in ('sh -c "$script"', 'python3 -c "print(0)"', '[[ -f file ]]',
                     'echo "$(wc -c <file)"; sh -c true', 'echo "$(wc -c <$(sh -c true))"'):
            self.assertTrue(gate.ambiguous_tail(line), line)

    def test_counting_lines_retains_other_command_checks(self):
        import integration_gate as gate
        count = '$(grep -c . "$WORK/calls")'
        self.assertFalse(gate.ambiguous_tail(f'if [ "{count}" -eq 2 ]; then'))
        self.assertTrue(gate.ambiguous_tail(count + '; bash -c true'))
        self.assertTrue(gate.ambiguous_tail('$(grep -c . "$(sh -c true)")'))
        self.assertTrue(gate.ambiguous_tail('$(grep -c . file) && [[ -f file ]]'))

    def observe(self, library, argument="one", filename="shared.sh", padding=20):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            worker = root / "copy"
            worker.mkdir()
            program = worker / "run-group"
            program.write_text('set -uo pipefail\nholds() {\n  :\n}\n'
                               'printf \'hello\\n\' >"$WORK/value"\n'
                               '. "$WORK/copy/outer.sh"\nrun "$1"\n')
            (worker / "outer.sh").write_text('. "$WORK/copy/$FILE"\n')
            (worker / filename).write_text("\n" * padding + 'run() { ' + library + '; }\n')
            sites, trace = root / "sites", root / "assertions"
            lines = gate.record_assertions(program)
            env = dict(os.environ, WORK=str(root), FILE=filename, SITE_LOG=str(sites),
                       ASSERTION_LOG=str(trace))
            subprocess.run(["bash", program, argument], env=env, check=True)
            return (gate.replay_commands(sites, lines, verified=5),
                    gate.revision_trace(lines, trace, root, ["ok"])[1],
                    gate.executed_sites(sites, lines, lines, True))

    def test_nested_source_preserves_commands_and_arguments_across_workers(self):
        import integration_gate as gate
        body = 'true; holds "label" "$1"; true'
        commands, calls, path = self.observe(body)
        self.assertEqual((commands, calls, path), self.observe(body))
        self.assertNotEqual(calls, self.observe(body, "two")[1])
        shifted = self.observe(body, padding=21)
        self.assertEqual((commands, calls), shifted[:2])
        other = self.observe(body, filename="other.sh")
        self.assertNotEqual(commands, other[0])
        self.assertNotEqual(calls, other[1])
        fewer = self.observe('true; holds "label" "$1"')
        self.assertFalse(gate.preserved(commands, fewer[0]))
        self.assertNotEqual(path, fewer[2])

    def test_command_variable_after_environment_assignments(self):
        self.observe('tool=/bin/sh; ONE=1 TWO="${SET-o/private}" "$tool" -c true; holds done')
        with self.assertRaises(ValueError):
            self.observe('tool=source; ONE=1 TWO=x "$tool" /dev/null; holds done')

    def test_assignment_cannot_hide_a_quoted_or_escaped_loader(self):
        for word in ("'source'", r"\source", 's"our"ce', "'.'"):
            with self.subTest(word=word), self.assertRaises(ValueError):
                self.observe(f'ONE=1 TWO=x {word} /dev/null; holds done')

    def test_hash_in_shell_expansion_is_not_a_trace_comment(self):
        self.observe('value="$(if [ "$1" = "${#1}" ]; then\n true\nfi)"; holds done')

    def test_assignment_does_not_dispatch_its_quoted_message(self):
        import integration_gate as gate
        self.assertEqual(gate.assignment_command(b'X=$(echo "$(echo two)")tail Y=2 echo arg'), "echo")
        self.assertEqual(gate.assignment_command(b'X=$(echo ")") Y=3 source ./lib.sh'), "source")
        self.assertIsNone(gate.assignment_command(b'X=$((1 + (2 * 3)))'))
        with self.assertRaises(ValueError):
            gate.assignment_command(b'X=$(echo one')
        self.observe('value="$(for entry in one; do echo "   $entry is unreadable"; done)"; holds done')
        for line in ('value="$(echo one)" source /dev/null "$(echo two)"',
                     'value="$(source /dev/null)"'):
            with self.assertRaises(ValueError):
                self.observe(line + '; holds done')

    def test_command_array_uses_its_first_executable(self):
        self.observe('args=(/bin/sh); "${args[0]}" -c true; holds done')
        self.observe('tool="$WORK/tool with spaces"; ln -s /usr/bin/true "$tool"; "$tool"; holds done')
        self.observe('args=(/bin/sh -c true); "${args[@]}"; holds done')
        self.observe('args=(python3 -c pass); data="$("${args[@]}")"; holds done')
        for declaration in ('args=(source /dev/null)', 'args=([1]=source [2]=/dev/null)'):
            with self.assertRaises(ValueError):
                self.observe(declaration + '; "${args[@]}"; holds done')

    def test_relative_source_within_the_worker_is_not_the_driver(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            program = root / "copy/run-group"
            lib = program.parent / "lib"
            lib.mkdir(parents=True)
            program.write_text('set -uo pipefail\nholds() {\n :\n}\n'
                               'root=/bin\nVAR=x "$root/sh" -c true || exit 1\n'
                               'file="shared lib.sh"\ncd lib/sub && . "../$file" arg && cd ../.. && run\n')
            (lib / "sub").mkdir()
            (lib / "shared lib.sh").write_text('run() { holds from_copy; }\n')
            sites, trace = root / "sites", root / "assertions"
            lines = gate.record_assertions(program)
            env = dict(os.environ, SITE_LOG=str(sites), ASSERTION_LOG=str(trace))
            subprocess.run(["bash", program], cwd=program.parent, env=env, check=True)
            self.assertIn(("lib/shared lib.sh", b"holds from_copy"), gate.replay_commands(sites, lines))
            self.assertEqual(gate.operations(trace, lines, root, False, [])[0][3], [b"from_copy"])
            gate.check_full_replay(lines, lines, trace, root, "ok    from_copy")
            with self.assertRaises(ValueError):
                gate.check_full_replay(lines, lines + ["false"], trace, root, "ok    from_copy")

    def test_library_relative_to_the_caller_and_non_loader_words(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            program = root / "copy/run-group"
            program.parent.mkdir()
            (program.parent / "lib.sh").write_text("run() { holds from_library; }\n")
            program.write_text('set -eu\nholds() {\n :\n}\n'
                               '. "$(dirname "${BASH_SOURCE[0]}")/lib.sh"\n'
                               'BIN_DIR=/usr/bin\n"${BIN_DIR}/true"\n'
                               'unset executable\n"${executable:-true}"\nrun\n')
            sites, trace = root / "sites", root / "assertions"
            lines = gate.record_assertions(program)
            env = dict(os.environ, SITE_LOG=str(sites), ASSERTION_LOG=str(trace))
            subprocess.run(["bash", program], cwd=root, env=env, check=True)
            self.assertIn(("lib.sh", b"holds from_library"), gate.replay_commands(sites, lines))
            self.assertEqual(gate.operations(trace, lines, root, False, [])[0][3], [b"from_library"])

    def test_relative_source_removed_by_project_retains_its_events(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            work = root / "work"
            work.mkdir()
            program = root / "copy/run-group"
            program.parent.mkdir()
            program.write_text('set -uo pipefail\nholds() {\n :\n}\n'
                               '[[ abc =~ (abc) ]]\n(. ./library.sh && cd sub && run)\n: "${BASH_REMATCH[1]}"\nrm library.sh\n')
            (work / "sub").mkdir()
            (work / "library.sh").write_text('run() { true; holds example; }\n')
            sites, trace = root / "sites", root / "assertions"
            lines = gate.record_assertions(program)
            env = dict(os.environ, SITE_LOG=str(sites), ASSERTION_LOG=str(trace))
            subprocess.run(["bash", program], cwd=work, env=env, check=True)
            self.assertFalse((work / "library.sh").exists())
            self.assertIn((("work", "library.sh"), b"true"), gate.replay_commands(sites, lines))
            self.assertEqual(gate.operations(trace, lines, root, False, [])[0][3], [b"example"])

    def test_variable_points_to_a_generated_library_removed_before_replay(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            work = root / "work"
            work.mkdir()
            program = root / "copy/run-group"
            program.parent.mkdir()
            program.write_text('set -uo pipefail\nholds() {\n :\n}\n'
                               'file="$PWD/my library.sh"\n. "$file"\nrun\nrm "$file"\n')
            (work / "my library.sh").write_text("\n" * 50 + 'run() { holds generated; }\n')
            sites, trace = root / "sites", root / "assertions"
            lines = gate.record_assertions(program)
            env = dict(os.environ, SITE_LOG=str(sites), ASSERTION_LOG=str(trace))
            subprocess.run(["bash", program], cwd=work, env=env, check=True)
            self.assertFalse((work / "my library.sh").exists())
            self.assertIn((("work", "my library.sh"), b"holds generated"),
                          gate.replay_commands(sites, lines))
            self.assertEqual(gate.operations(trace, lines, root, False, [])[0][3], [b"generated"])

    def test_computed_loads_with_a_shared_name(self):
        self.relative_loads('. "./${missing_name_158:-lib}.sh"', 'source "./${file%.txt}.sh"')

    def test_two_relative_loads_with_the_same_name_keep_distinct_origins(self):
        self.relative_loads('. ./lib.sh', '. ./lib.sh')

    def relative_loads(self, first, second):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            program = root / "copy/run-group"
            program.parent.mkdir()
            for name in ("left", "right"):
                lib = program.parent / name
                lib.mkdir()
                (lib / "lib.sh").write_text(name + "() { holds check; }\n")
            program.write_text('set -uo pipefail\nholds() {\n :\n}\n'
                               'unset missing_name_158\nfile=lib.txt\n'
                               f'cd left && {first}\ncd ../right && {second}\n'
                               'cd .. && left && right\n')
            sites, trace = root / "sites", root / "assertions"
            lines = gate.record_assertions(program)
            env = dict(os.environ, SITE_LOG=str(sites), ASSERTION_LOG=str(trace))
            subprocess.run(["bash", program], cwd=program.parent, env=env, check=True)
            calls = gate.operations(trace, lines, root, False, [])
            self.assertEqual([line[0] for _, _, line, _ in calls], ["left/lib.sh", "right/lib.sh"])
            commands = gate.replay_commands(sites, lines)
            self.assertIn(("left/lib.sh", b"holds check"), commands)
            self.assertIn(("right/lib.sh", b"holds check"), commands)

    def test_missing_or_ambiguous_source_cannot_borrow_the_other_file(self):
        import integration_gate as gate
        for other, load in (
                ("function run { holds check; }", '. "$f"'),
                ("run()\n{ holds check; }", '. "$f"'),
                (None, '. "$f"'),
                (None, 'VAR=x . ./lib.sh'),
                (None, 'VAR=$(echo one) source ./lib.sh'),
                (None, "VAR=$(echo one) 'source' ./lib.sh"),
                (None, 'part=our\nVAR=1 s${part}ce ./lib.sh'),
                (None, 'A=$(echo x)tail B=y . ./lib.sh'),
                (None, 'A=$((1 + 2)) B=y builtin source ./lib.sh'),
                (None, 'holds test . ./lib.sh'),
                (None, "'source' ./lib.sh"),
                (None, 's"our"ce ./lib.sh'),
                (None, '`echo source` ./lib.sh'),
                (None, '{source,./lib.sh}'),
                (None, 's`printf our`ce ./lib.sh'),
                (None, 'X=1 {source,./lib.sh}'),
                (None, r's\ource ./lib.sh'),
                (None, "s'our'ce ./lib.sh"),
                (None, 'part=our\ns${part}ce ./lib.sh'),
                (None, 's"our"ce ./lib.sh a=b c'),
                (None, "'.' ./lib.sh"),
                (None, 'args=(command . ./lib.sh)\n"${args[@]}"'),
                (None, 'args=(source)\n"${args[0]}" ./lib.sh'),
                (None, '"${loader:-source}" ./lib.sh'),
                (None, 'VAR+=x . ./lib.sh'),
                (None, r'\source ./lib.sh'),
                (None, r'\. ./lib.sh'),
                (None, 'loader=source\n"$loader" ./lib.sh'),
                (None, 'args=(source ./lib.sh)\n"${args[@]}"'),
                (None, 'command -p . ./lib.sh'),
                (None, 'command builtin . ./lib.sh'),
                (None, 'step() { command "$@"; }\nstep . ./lib.sh'),
                (None, 'step() { builtin "$@"; }\nstep . ./lib.sh'),
                (None, 'step() { VAR=x "$@"; }\nstep . ./lib.sh'),
                (None, 'step() { "$1" "$2"; }\nstep . ./lib.sh'),
                (None, 'holds test command . ./lib.sh'),
                (None, 'holds test builtin source ./lib.sh'),
                (None, 'step() { "$@" >/dev/null 2>&1; }\nstep . ./lib.sh'),
                (None, 'step() { "${@:2}"; }\nstep name source ./lib.sh'),
                (None, 'command . ./lib.sh'),
                (None, 'builtin . ./lib.sh'),
                (None, 'builtin source ./lib.sh'),
                (None, '. ./"lib.sh"\n. ./empty.sh')):
            with self.subTest(other=other, load=load), tempfile.TemporaryDirectory() as folder:
                root = Path(folder).resolve()
                program = root / "copy/run-group"
                for name in ("left", "right"):
                    lib = program.parent / name
                    lib.mkdir(parents=True)
                    body = other if name == "right" and other else "run() { holds check; }"
                    (lib / "lib.sh").write_text(body + "\n")
                (program.parent / "right/empty.sh").write_text("# empty\n")
                cleanup = "" if other else "rm ../left/lib.sh\n"
                program.write_text('set -uo pipefail\nholds() {\n shift; "$@"\n}\n'
                                   'f=./lib.sh\ncd left && . "$f"\ncd ../right && ' + load + '\n'
                                   + cleanup + 'run\n')
                sites, trace = root / "sites", root / "assertions"
                lines = gate.record_assertions(program)
                env = dict(os.environ, SITE_LOG=str(sites), ASSERTION_LOG=str(trace))
                result = subprocess.run(["bash", program], cwd=program.parent, env=env)
                self.assertEqual(result.returncode, 0)
                with self.assertRaises(ValueError):
                    gate.replay_commands(sites, lines)

    def test_mixed_load_directories_and_rewritten_copy(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            program = root / "copy/run-group"
            sub = program.parent / "sub"
            sub.mkdir(parents=True)
            (program.parent / "first.sh").write_text("first() { holds original; }\n")
            (sub / "next.sh").write_text("second() { holds another; }\n")
            program.write_text('set -uo pipefail\nholds() {\n :\n}\n'
                               '. "$PWD/first.sh"\nfirst\ncd sub && . ./next.sh\nsecond\n'
                               'echo replaced >../first.sh\n')
            sites, trace = root / "sites", root / "assertions"
            lines = gate.record_assertions(program)
            env = dict(os.environ, SITE_LOG=str(sites), ASSERTION_LOG=str(trace))
            subprocess.run(["bash", program], cwd=program.parent, env=env, check=True)
            calls = gate.operations(trace, lines, root, False, [])
            self.assertEqual([line[0] for _, _, line, _ in calls], ["first.sh", "sub/next.sh"])
            self.assertIn("holds original", calls[0][2][1])
            self.assertIn(("first.sh", b"holds original"), gate.replay_commands(sites, lines))

    def test_bad_positions_and_incomplete_records_fail_closed(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            program = root / "copy/run-group"
            sites = root / "sites"
            for source, number in [(program, 0), (program, 2), (root / "other", 1),
                                   (root / "copy/missing", 1)]:
                sites.write_bytes(b"\0".join([os.fsencode(source), b"", str(number).encode(), b":", b""]))
                with self.assertRaises(ValueError):
                    gate.executed_sites(sites, [":"], [":"], False)
            sites.write_bytes(b"\0".join([b"holds", os.fsencode(program), b"", b"1", b"1", b"2", b""]))
            with self.assertRaises(ValueError):
                gate.operations(sites, [":"], root, False, [])
            sites.write_bytes(b"missing terminator")
            with self.assertRaises(ValueError):
                gate.operations(sites, [":"], root, False, [])

    def test_library_command_cannot_inherit_write_or_verified_exemptions(self):
        for padding in (3, 4):
            with self.subTest(padding=padding):
                first = self.observe('true; holds a', padding=padding)
                second = self.observe('false; holds a', padding=padding)
                self.assertNotEqual(first[0], second[0])


class RetryScope(unittest.TestCase):
    def test_scoped_marker_follows_only_a_fix_of_the_same_pull(self):
        import runpy
        import stack
        checker = runpy.run_path(str(stack.ROOT / "tools/whole-way.py"))
        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "stack-gates"
            folder.mkdir()
            change = Path(tmp) / "candidate"
            change.mkdir()
            path = change / "file"
            def comparison(value, pr):
                path.write_text(value)
                inputs = [False, "base", value, "report"]
                history = stack.retry_history(folder, value * 64, inputs, pr, change)
                return history / checker["snapshot_key"]([stack.ROOT, change])
            def marker(history, failed=None):
                return checker["retry_hint"](history, "phase", "job", failed)
            prior = comparison("a", "10")
            marker(prior, True)
            (prior / "passed").touch()
            self.assertFalse(marker(comparison("b", "11")))
            fix = comparison("c", "10")
            self.assertTrue(marker(fix))
            self.assertFalse((fix / "passed").exists())
            marker(fix, False)
            self.assertFalse(marker(comparison("d", "10")))
            # Revisiting an earlier tree must not resurrect its old priorities.
            returned = comparison("a", "10")
            self.assertFalse(marker(returned))
            self.assertTrue((returned / "passed").is_file())
            marker(returned, True)
            self.assertTrue(marker(comparison("a", "10")))


    def test_unavailable_or_mismatched_comparison_uses_the_checked_tree(self):
        import sys
        from unittest.mock import patch
        with patch.object(sys, "path", [str(Path(__file__).resolve().parent), *sys.path]):
            import stack

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "stack-gates"
            path = Path(tmp) / "unseen/steps/head"
            path.parent.mkdir(parents=True)
            valid = dict(task="a" * 64, tree="head", base="base")
            for record in (None, "{", "[]", json.dumps(dict(valid, task="x" * 64)),
                           json.dumps(dict(valid, tree="other")), json.dumps(dict(valid, base="other"))):
                if record is not None:
                    path.write_text(record)
                inputs = [False, "base", "head", "report"]
                self.assertEqual(stack.retry_history(folder, "key", inputs, None),
                                 folder / "key.partial/retries")


class IntegrationFixture(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        repo = home / "repo"
        tools = repo / "tools"
        tools.mkdir(parents=True)
        self.repo, self.log, self.result = repo, home / "log", home / "result"
        self.result.write_text("first")
        self.env = dict(os.environ, HOME=str(home), STACK_RETRY_PR="", PATH=str(home) + os.pathsep + os.environ["PATH"],
                        LOG=str(self.log), URL=str(repo), GIT_CONFIG_GLOBAL=os.devnull,
                        CHECKER=str(Path(__file__).resolve().with_name("whole-way.py")))
        for file in ("merge.sh", "stack.py", "preflight.py", "integration_gate.py"):
            shutil.copy2(Path(__file__).with_name(file), tools)
        (tools / "whole-way.py").write_text("""
if __name__ == '__main__':
    import os, sys, time
    from pathlib import Path
    log = Path(os.environ["LOG"])
    if os.getenv("TEST_RETRY"):
        hints = Path(sys.argv[sys.argv.index("--retry-history") + 1])
        from concurrent.futures import ThreadPoolExecutor
        import runpy
        completed = runpy.run_path(os.environ["CHECKER"])["completed"]
        failed = os.getenv("TEST_RETRY") == "fail"
        order = []
        def check(name):
            order.append(name)
            return failed and name == "last"
        with ThreadPoolExecutor(max_workers=1) as pool:
            results = dict(completed(pool, ["first", "last"], check, hints, "base checker"))
        assert set(results) == {"first", "last"}
        with log.open("a") as out:
            print(",".join(order), file=out)
        if any(results.values()):
            (hints / "passed").touch()
            sys.exit(1)
        assert not (hints / "passed").exists()
        sys.exit(0)
    if os.getenv("EXPECT_INPUT"):
        assert (Path(sys.argv[2]) / "input").read_text() == "a"
    with log.open("a") as out:
        print("gate", file=out)
    time.sleep(0.2)
    sys.exit(int(log.with_suffix(".fail").exists()))
""")
        def script(path, body):
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("#!/bin/sh\n" + body)
            path.chmod(0o755)
        script(tools / "scripts-key.sh", """
if test -n "$EXPECT_INPUT" && test "$1" != "${1%/change}"; then test -f "$1/input" || exit 1; fi
echo same
""")
        script(repo / "templates/review/lib/standards-issue.sh", r"""
set -eu
test ! -f "$LOG.reject" || exit 1
if [ -n "${FIXTURE_TRACKER:-}" ]; then
  test "$1" = --close && test "$STACK_ISSUES" = fixture/issues || exit 1
  gh issue close "$2" --repo "$STACK_ISSUES" --body-file "$3"
fi
cat "$3" >"$LOG.closed"
echo closed >>"$LOG"
if [ "$2" = "${STOP_AFTER_CLOSE:-}" ]; then exit 1; fi
""")
        script(home / "gh", r"""
case "$*" in
  "repo view --json url"*) echo "$URL";;
  "repo view --json nameWithOwner"*) echo fixture/repo;;
  "pr view 1 --json headRefOid"*) printf '%s\tmain\n' "$HEAD_ID";;
  "pr view 1 --json mergeCommit"*) echo "$HEAD_ID";;
  "api repos/fixture/repo/pulls/1") printf '{"number":1,"head":{"sha":"%s"},"base":{"ref":"main","sha":"%s"},"state":"open","draft":false,"merged":false}' "$HEAD_ID" "$(git rev-parse main)";;
  "api repos/fixture/repo/stacks"*) echo '[]';;
  "pr merge 1 "*) if [ -n "${CHANGE_REPORT:-}" ]; then echo changed >"$CHANGE_REPORT"; fi
                   echo publish >>"$LOG"; test ! -f "$LOG.pause";;
  *) exit 2;;
esac
""")
        script(repo / "templates/review/lib/selftest.sh", "exit 0")
        (tools / "preflight.py").write_text("def early(root): return True\n")
        self.git("init", "-q", "-b", "main")
        self.git("config", "user.name", "test")
        self.git("config", "user.email", "test@example.invalid")
        self.commit("base")
        self.git("checkout", "-qb", "candidate")
        self.propose("a")
        self.git("checkout", "-q", "main")
        self.merge = ("bash", "tools/merge.sh", "1", "1", str(self.result))

    def git(self, *args):
        return subprocess.check_output(["git", *args], cwd=self.repo, env=self.env, text=True).strip()

    def commit(self, name):
        self.git("add", ".")
        self.git("commit", "-qm", name)

    def propose(self, value):
        (self.repo / "input").write_text(value)
        self.commit(value)
        self.env["HEAD_ID"] = self.git("rev-parse", "HEAD")
        receipts = self.repo / ".git/unseen"
        receipts.mkdir(exist_ok=True)
        (receipts / self.git("rev-parse", "HEAD^{tree}")).touch()

    def invoke(self, *args, succeeds=True):
        result = subprocess.run(args, cwd=self.repo, env=self.env, capture_output=True, text=True)
        self.assertEqual(result.returncode == 0, succeeds, result.stdout + result.stderr)
        return result.stdout + result.stderr

    def record_comparison(self, base, head, task):
        folder = self.repo / ".git/unseen"
        name = self.git("rev-parse", head + "^{tree}")
        receipt = f"{task}\nprovider=codex\n"
        for path in (folder, folder / "codex", folder / "steps"):
            path.mkdir(exist_ok=True)
        for path in (folder, folder / "codex"):
            (path / name).write_text(receipt)
        (folder / "steps" / name).write_text(json.dumps(dict(
            base=self.git("rev-parse", base + "^{tree}"), tree=name, receipt=receipt,
            task=hashlib.sha256(task.read_bytes()).hexdigest())))

    def export(self, succeeds=True):
        target = self.repo.parent / "export"
        target.mkdir()
        self.invoke("python3", "-B", "-c",
                    "import sys; sys.path.insert(0, 'tools'); import stack; stack.unpack(*sys.argv[1:])",
                    self.env["HEAD_ID"], str(target), succeeds=succeeds)
        return target

    def tip_fixture(self, edits, *, warm=False, broken=None):
        source = Path(__file__).resolve().parents[1]
        lib = Path("templates/review/lib")
        paths = [lib / "selftest_groups.py", Path("tools/selftest_context.py"),
                 Path("tools/scripts-key.sh")]
        if (source / "tools/check_workers.py").is_file():
            paths.append(Path("tools/check_workers.py"))
        for path in paths:
            shutil.copy2(source / path, self.repo / path)
        for directory in (".claude", ".githooks"):
            (self.repo / directory).mkdir()
            (self.repo / directory / "marker").touch()
        for path in ("update.sh", "VERSION"):
            (self.repo / path).touch()
        suites = ("review", "publish", "setup", "update", "tools")
        manifest = {s: dict(files=[], exclude=["selftest.sh"]) for s in suites}
        (self.repo / lib.parent / "selftest-inputs.json").write_text(json.dumps(manifest))
        script = self.repo / lib / "selftest.sh"
        launcher = (source / lib / "selftest.sh").read_text().split("# suite: fixtures")[0]
        body = launcher + "# suite: fixtures\ntrue\n# suite: review\n"
        for n in range(21):
            body += f"# part: p{n}\necho p{n} >>'{self.log}'\ntrue # v{n}\n"
        for suite in suites[1:]:
            body += f"# suite: {suite}\necho {suite} >>'{self.log}'\n"
        body += "# suite: finish\ntrue\n"
        if broken is not None:
            body = body.replace(f"true # v{broken}\n", "exit 1\n")
        script.write_text(body)
        self.commit("group fixture")
        if warm:
            self.invoke(str(script))
            self.log.unlink()
        self.git("checkout", "-qb", "series")
        return self.write_series(edits)

    def write_series(self, edits):
        script = self.repo / "templates/review/lib/selftest.sh"
        body = script.read_text()
        heads = []
        for n, command in edits:
            start = body.index(f"# part: p{n}\n")
            pos = body.index("\n", body.index("echo ", start)) + 1
            body = body[:pos] + command + body[body.index("\n", pos):]
            script.write_text(body)
            self.commit(f"change {len(heads)}")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        return heads

    def integration_heads(self, count, *, bad=None, checker=None, repeat=None, documents=(), remove_case=False, no_commands=False):
        tools = self.repo / "tools"
        for name in ("integration_gate.py", "selftest_context.py", "faults.py", "check_workers.py"):
            shutil.copy2(Path(__file__).with_name(name), tools)
        source = Path(__file__).resolve().parents[1]
        for folder in ("templates/review/lib", "tools/stand-ins"):
            for path in (source / folder).rglob("*"):
                target = self.repo / path.relative_to(source)
                if path.is_file() and path.suffix != ".md" and not target.exists() and "__pycache__" not in path.parts:
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(path, target)
        (self.repo / "AGENTS.md").write_text(
            "`permissions.py --install`\n`publish.sh --check`\n`number.sh task`\n")
        for name in ("update.sh", "VERSION"):
            shutil.copy2(source / name, self.repo / name)
        # Keep the real scheduler. Only replace the execution of the jobs
        # it selects, so extra scenarios and mutation batches remain visible.
        (tools / "whole-way.py").write_text("""
import os, runpy, sys
from pathlib import Path
real = runpy.run_path(REAL_CHECK_PATH)
if __name__ == "__main__":
    if os.getenv("EXPECT_COMMITTED_BASE"):
        assert Path.cwd().resolve() != Path(os.environ["EXPECT_COMMITTED_BASE"]).resolve()
        assert not Path("local-copy").exists()
        assert not Path("templates/review/lib/__pycache__/sample.pyc").exists()
    def record(label, names):
        with open(os.environ["LOG"], "a") as out:
            for name in names:
                print(label, name, file=out)
    # Count inside the actual worker. Preserve filtering, dispatch, retry
    # and reuse. Replace only the expensive project and subprocess bodies.
    import threading
    local = threading.local()
    checked = real["checked"]
    def observe(progress, phase, name, job, passed):
        def execute():
            local.name = name
            return job()
        return checked(progress, phase, name, execute, passed)
    def regular(*args):
        record("scenario", [local.name])
        return []
    def candidate(command, names, *args, **kwargs):
        if len(args) >= 2 and args[1]:
            record("mutation", [local.name])
        elif "--only" not in command and "--shell-probe" not in command and "--text-probe" not in command:
            record("candidate", names)
        return 0
    gate = real["gate"]
    gate.__globals__.update(HERE=str(Path(__file__).parent.resolve()), checked=observe,
                            World=lambda *a: None, every_file=lambda *a: [], halved=regular,
                            try_way=regular, run_candidate=candidate,
                            check_workers=lambda: dict(capacity=lambda: 3,
                                worker=lambda: open(os.devnull), inherited=lambda: False))
    report = Path(sys.argv[sys.argv.index("--result")+1]).read_text()
    record("report", [report])
    if "OBSERVED_PROMPT" in os.environ:
        prompt = Path(sys.argv[2], os.environ["OBSERVED_PROMPT"])
        if "BROKEN" in prompt.read_text():
            raise SystemExit("invalid installed prompt")
    failures = gate(sys.argv[2], report)
    if failures:
        raise SystemExit(str(failures))
    with open(os.environ["LOG"], "a") as out:
        print("gate", file=out)
else:
    globals().update(real)
    original_prove = prove
    def prove(root, batch, *args, **kwargs):
        with open(os.environ["LOG"], "a") as out:
            for name in batch:
                print("local", name, file=out)
        return original_prove(root, batch, *args, **kwargs)
""".replace("REAL_CHECK_PATH", repr(str(Path(__file__).with_name("whole-way.py").resolve()))))
        self.env["REAL_CHECK"] = str(Path(__file__).with_name("whole-way.py").resolve())
        for i in range(count):
            (tools / f"test_item{i}.py").write_text(
                "import unittest\n"
                "from pathlib import Path\n"
                "class Baseline(unittest.TestCase):\n"
                "    def test_module_location(self): self.assertEqual(Path(__file__).parent.name, 'tools')\n")
        suite = self.repo / "templates/review/lib/selftest.sh"
        if remove_case:
            suite.write_text("#!/bin/sh\nexit 0\ncheck original\n")
        for name in documents:
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("# Guide\n")
        import integration_gate
        commands = integration_gate.command_inputs(self.repo)
        readers = integration_gate.scenario_signature(self.repo, commands)
        # The copied driver consults its own audit when planning a stack.
        # Keep the fixed file hashes of the scripts copied unchanged.
        inventory = json.loads(Path(__file__).with_name("project-inputs.json").read_text())
        fixed = inventory["fixed_paths"]
        probe = tools / "test_hidden_target.py"
        if probe.exists():
            fixed["tools/test_hidden_target.py"] = hashlib.sha256(probe.read_bytes()).hexdigest()
        # The local key and issue stand-ins only examine the supplied
        # input and log. Bind this audit to those two exact replacements.
        for key in ("tools/scripts-key.sh", "templates/review/lib/standards-issue.sh"):
            inventory["shell_readers"][key] = hashlib.sha256((self.repo / key).read_bytes()).hexdigest()
        # The synthetic driver only records calls and reads its external report.
        # Its data audit must stay bound to this exact driver after later edits.
        fixed["tools/whole-way.py"] = hashlib.sha256((tools / "whole-way.py").read_bytes()).hexdigest()
        (tools / "project-inputs.json").write_text(json.dumps(dict(
            readers=readers, independent_data=readers, fixed_paths=fixed,
            shell_readers=inventory["shell_readers"], non_inputs=inventory["non_inputs"],
            library_reads=inventory["library_reads"], after_merge=inventory["after_merge"])))
        if no_commands:
            readers = integration_gate.scenario_signature(self.repo, set())
            (tools / "project-inputs.json").write_text(json.dumps(dict(readers=readers, independent_data=readers, standalone=[], fixed_paths=fixed)))
        self.commit("checker")
        self.git("checkout", "-qb", "series")
        heads = []
        for i in range(count):
            if i == 0 and remove_case:
                suite.write_text("#!/bin/sh\nexit 0\n")
            elif i < len(documents):
                with (self.repo / documents[i]).open("a") as out:
                    out.write("Clarify the example.\n")
            elif checker == i:
                with (tools / "whole-way.py").open("a") as out:
                    out.write("# revised checker\n")
            else:
                item = i-1 if i == repeat else i
                with (tools / f"test_item{item}.py").open("a") as out:
                    out.write(f"class Check{i}(unittest.TestCase):\n")
                    out.write(f"    def test_feature(self): self.assertTrue({bad != i})\n")
            self.commit(str(i))
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        return heads


class Integration(IntegrationFixture):
    def test_optional_successor_cannot_hold_the_requested_path(self):
        (self.repo / "tools/preflight.py").write_text(
            "def early(root): return 'reject-this' not in "
            "(root / 'templates/review/lib/selftest.sh').read_text()\n")
        self.middle_path("true # reject-this", False)

    def test_stale_successor_stops_at_requested_pr(self):
        self.middle_path("true # third", True)

    def test_middle_pr_discovers_tip_and_resumes_from_a_fresh_process(self):
        self.middle_path("true # third", False)

    def middle_path(self, last, stale):
        self.env["HOME"] = str(self.repo.parent)
        heads = self.tip_fixture([(0, "true # first"), (1, "true # second"), (2, last)], warm=True)
        if stale:
            heads[-1] = self.git("rev-parse", "candidate")
        expected = 2 if stale or "reject-this" in last else 3
        self.git("branch", "lower", heads[0])
        self.env["MIDDLE"] = heads[1]
        self.env["ROWS"] = json.dumps([
            dict(number=i + 1, headRefOid=head, headRefName=name,
                 baseRefName=parent, isCrossRepository=False)
            for i, (head, name, parent) in enumerate(zip(
                heads, ["lower", "middle", "tip"], ["main", "lower", "middle"]))])
        (self.repo.parent / "gh").write_text(r"""#!/bin/sh
case "$*" in
  "repo view --json url"*) echo "$URL";;
  "repo view --json nameWithOwner,defaultBranchRef") echo '{"nameWithOwner":"fixture/repo","defaultBranchRef":{"name":"main"}}';;
  "pr view 2 --json headRefOid"*) printf '%s\tlower\n' "$MIDDLE";;
  "pr list "*) echo "$ROWS";;
  *) exit 2;;
esac
""")
        result = subprocess.run(["bash", "tools/merge.sh", "2", "2", str(self.result)],
                                cwd=self.repo, env=self.env, capture_output=True, text=True, timeout=120)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Use --stack", result.stderr, result.stdout + result.stderr)
        self.assertEqual([x for x in result.stdout.splitlines() if x.startswith("Checking ")],
                         ["Checking " + heads[expected-1]])
        work = [f"p{i}" for i in range(expected)]
        self.assertCountEqual(self.log.read_text().splitlines(), work)
        self.invoke("bash", "tools/merge.sh", "--check-pr", "2")
        self.assertCountEqual(self.log.read_text().splitlines(), work)

    def test_tip_rejects_reversed_ancestry(self):
        heads = self.tip_fixture([(1, "true # lower"), (2, "true # upper")])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *reversed(heads), succeeds=False)
        self.assertFalse(self.log.exists())

    def test_tip_rejects_failed_lower_preflight(self):
        (self.repo / "tools/preflight.py").write_text(
            "def early(root): return 'reject-this' not in "
            "(root / 'templates/review/lib/selftest.sh').read_text()\n")
        heads = self.tip_fixture([(1, "true # reject-this"), (1, "true # repaired")])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertFalse(self.log.exists())

    def test_tip_two_rounds_after_local_repairs(self):
        faults = {2, 6}
        edits = [(n, f"true # change {n}") for n in range(9)]
        broken = [(n, "exit 1" if n in faults else text) for n, text in edits]
        heads = self.tip_fixture(broken, warm=True)
        for expected, chain in [(False, heads), (True, None)]:
            if chain is None:
                self.git("checkout", "-qb", "repaired")
                chain = self.write_series(edits)
            result = subprocess.run(["bash", "tools/merge.sh", "--check-stack", *chain],
                                    cwd=self.repo, env=self.env, capture_output=True,
                                    text=True, timeout=180)
            self.assertEqual(result.returncode == 0, expected, result.stdout + result.stderr)
            self.assertEqual([line for line in result.stdout.splitlines()
                              if line.startswith("Checking ")], ["Checking " + chain[-1]])
            self.assertNotIn("Additional checks", result.stdout)
            self.assertCountEqual(self.log.read_text().splitlines(),
                                  [f"p{n}" for n in (faults if expected else range(9))])
            self.log.unlink()

    def test_closure_checks_the_destination_before_contacting_github(self):
        self.git("config", "standards.issues", "other/issues")
        self.env["STACK_ISSUES"] = "fixture/issues"
        (self.repo.parent / "gh").write_text("""#!/bin/sh
echo "$1 $2" >>"$LOG"
case "$1 $2" in
  "repo view") echo PRIVATE;;
  "issue close") test "$5" = "fixture/issues";;
  *) exit 1;;
esac
""")
        script = Path(__file__).resolve().parents[1] / "templates/review/lib/standards-issue.sh"
        args = ("bash", str(script), "--close", "1", str(self.result))
        self.invoke(*args, succeeds=False)
        self.assertFalse(self.log.exists())
        self.git("config", "standards.issues", "fixture/issues")
        self.invoke(*args)
        self.assertEqual(self.log.read_text().splitlines(), ["repo view", "issue close"])

    def test_long_stack_through_merge_command(self):
        self.land_chain(linked=True)

    def test_land_with_only_the_full_base_pass(self):
        heads = self.tip_fixture([(i, f"true # change {i}") for i in range(4)], warm=True)
        (self.repo / ".git/selftest/groups").rename(self.repo.parent / "old-groups")
        self.land_chain(linked=True, heads=heads)
        self.assertCountEqual([row for row in self.log.read_text().splitlines()],
                              ["closed", "gate"] * len(heads) + [f"p{n}" for n in range(21)] + ["publish", "setup", "update", "tools"])

    def test_long_chain_creates_stack_before_merge(self):
        self.land_chain(linked=False)

    def stale_parent_chain(self, *, moved=None, unrelated=False, review=""):
        heads = self.integration_heads(4)
        self.env["OLD_PARENT"] = self.git("rev-parse", "HEAD") if unrelated else heads[0]
        for i, head in enumerate(heads[1:]):
            self.git("branch", f"branch{i}", heads[0] if moved == i else head)
        blocked = moved is not None or unrelated or bool(review)
        self.land_chain(True, heads[1:], rejected=blocked, review=review,
                        error=("PR 2: changes requested" if review else
                               "Stack order or parent changed" if blocked else None))

    def test_live_stack_survives_old_parent_metadata(self):
        self.stale_parent_chain()
        self.assert_jobs(1)

    def test_old_parent_cannot_hide_moved_parent(self):
        self.stale_parent_chain(moved=0)

    def test_old_parent_cannot_hide_moved_child(self):
        self.stale_parent_chain(moved=1)

    def test_old_parent_cannot_use_common_base(self):
        self.stale_parent_chain(unrelated=True)

    def test_old_parent_still_checks_review(self):
        self.stale_parent_chain(review="CHANGES_REQUESTED")

    def test_middle_review_stops_before_shared_checks(self):
        self.land_chain(True, self.integration_heads(3), rejected=True,
                        review="CHANGES_REQUESTED", error="PR 2: changes requested")

    def test_resume_rechecks_review_without_repeating_shared_checks(self):
        self.land_chain(True, self.integration_heads(3), review_on_resume=True)
        self.assert_jobs(1)

    def test_land_across_restored_launcher(self):
        self.land_chain(linked=True, heads=self.changed_launcher_chain())

    def test_shared_gate_through_merge_command(self):
        self.land_chain(True, self.integration_heads(9))
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 1)

        self.assert_jobs(1)
        self.assertEqual([row for row in self.log.read_text().splitlines()
                          if row.startswith("report ")], ["report task 9"])

    def test_shared_chain_does_not_authorize_an_individual_merge(self):
        heads = self.integration_heads(2)
        self.land_chain(True, heads)
        self.assert_jobs(1)
        self.invoke("bash", "tools/merge.sh", "--check-merge", heads[0],
                    str(self.repo.parent / "step1"))
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 2)
        self.assertIn("report task 1", self.log.read_text().splitlines())

    def test_only_standalone_shell_tests_share_project_probes(self):
        import integration_gate as gate
        import runpy
        self.integration_heads(2)
        key = runpy.run_path(self.env["REAL_CHECK"])["snapshot_key"]
        tip = self.repo.parent / "tip"
        shutil.copytree(self.repo, tip, ignore=shutil.ignore_patterns(".git"))
        test = tip / "tools/test-added.sh"
        test.write_text("#!/bin/bash\ntrue\n")
        test.chmod(0o755)
        self.assertTrue(gate.same_project_readers(self.repo, tip, key))
        test.rename(tip / "tools/added.sh")
        self.assertFalse(gate.same_project_readers(self.repo, tip, key))

    def test_distinct_selftest_parts_share_only_until_a_collision(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        script = self.repo / "templates/review/lib/selftest.sh"
        source = Path(__file__).resolve().parents[1]
        shutil.copy2(source / "tools/scripts-key.sh", self.repo / "tools/scripts-key.sh")
        body = "#!/bin/bash\nexit 0\n\n# suite: fixtures\ntrue\n# suite: review\n"
        for n in range(9):
            body += f'# part: p{n}\ncheck "label{n}" 0 "ok" 0 result\n'
        for name in ("publish", "setup", "update", "tools", "finish"):
            body += f"# suite: {name}\ntrue\n"
        script.write_text(body)
        self.commit("separate programs")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "parts")
        heads, reports = [], []
        for index, n in enumerate([*range(9), 2]):
            label = f"revision-{index}"
            body = body.replace(f'check "label{n}"', f'# {label}\ncheck "label{n}"')
            script.write_text(body)
            self.commit("document check")
            heads.append(self.git("rev-parse", "HEAD"))
            report = self.result.with_name(label)
            report.write_text(f"Document assertion {label}")
            reports.append(report)
        script.write_text(body.replace("# suite: fixtures\n", "# suite: fixtures\n# shared change\n"))
        self.commit("shared setup")
        heads.append(self.git("rev-parse", "HEAD"))
        reports.append(self.result)
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            ranges = stack.integration_ranges(base, heads, reports)
        self.assertEqual(ranges, [range(9), range(9, 10), range(10, 11)])

    def test_workflow_and_selftest_cannot_mask_one_another(self):
        import integration_gate as gate
        pair = [({"templates/review/lib/common.sh"}, {"project"}),
                ({"templates/review/lib/selftest.sh"}, {"self-test"})]
        for order in (pair, pair[::-1]):
            self.assertEqual(list(gate.integration_batches(order)), [range(1), range(1, 2)])

    def test_only_audited_command_edits_can_share_project_probes(self):
        import integration_gate
        import runpy
        self.integration_heads(2)
        key = runpy.run_path(self.env["REAL_CHECK"])["snapshot_key"]
        command = self.repo / "tools/send.py"
        command.write_text("print(1)")
        names = integration_gate.command_inputs(self.repo)
        readers = integration_gate.scenario_signature(self.repo, names)
        (self.repo / "tools/project-inputs.json").write_text(json.dumps(dict(readers=readers)))
        tip = self.repo.parent / "tip"
        shutil.copytree(self.repo, tip, ignore=shutil.ignore_patterns(".git"))
        changed = tip / "tools/send.py"
        changed.write_text("print(2)")
        same = integration_gate.same_project_readers
        self.assertTrue(same(self.repo, tip, key))
        changed.chmod(0o755)
        self.assertFalse(same(self.repo, tip, key))
        changed.chmod(command.stat().st_mode)
        (tip / "tools/whole-way.py").write_text("import send")
        self.assertFalse(same(self.repo, tip, key))

    def issue_with_error_handler(self, lib):
        issue = lib / "standards-issue.sh"
        issue.write_text(f'#!/bin/bash\nLIB_DIR="{lib}"\n. "$LIB_DIR/common.sh"\nnames_next_step\n'
                         + issue.read_text())
        return issue

    def command_chain(self, settings=(), *, count=9):
        import integration_gate
        self.integration_heads(2)
        lib = self.repo / "templates/review/lib"
        issue = self.issue_with_error_handler(lib)
        paths = []
        for number in range(count):
            if number % 2:
                path = self.repo / "templates/review/lib" / f"extra{number}.sh"
                path.write_text('#!/bin/bash\n. "$LIB_DIR/common.sh"\nnames_next_step\nexit 0\n')
            else:
                path = self.repo / "tools" / f"export{number}.py"
                path.write_text('def run(): return 1\n')
            paths.append(path)
        commands = integration_gate.command_inputs(self.repo)
        readers = integration_gate.scenario_signature(self.repo, commands)
        # Keep the driver and shell audit from integration_heads. Only
        # the issue stand-in acquired the common error handler above.
        manifest = self.repo / "tools/project-inputs.json"
        inventory = json.loads(manifest.read_text())
        inventory.update(readers=readers, independent_data=readers)
        inventory["shell_readers"][issue.relative_to(self.repo).as_posix()] = (
            hashlib.sha256(issue.read_bytes()).hexdigest())
        manifest.write_text(json.dumps(inventory))
        self.commit("audit")
        self.git("checkout", "-qb", "commands")
        heads = []
        setting = self.repo / "temporary.conf"
        for value in settings:
            if value is None:
                setting.unlink()
            else:
                setting.write_text(value)
            self.commit("change setting")
            heads.append(self.git("rev-parse", "HEAD"))
        for path in paths:
            old = path.read_text()
            path.write_text(old.replace("return 1", "return 2").replace("exit 0", "echo updated\nexit 0"))
            self.commit(path.name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        return heads

    def test_restore_sharing_only_after_reverting_the_unknown_input(self):
        import stack
        from unittest.mock import patch
        heads = self.command_chain(("temporary", None))
        base = self.git("rev-parse", "HEAD")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*len(heads)),
                             [range(1), range(1, 2), range(2, 11)])

    def test_unreverted_input_keeps_unverified_commands_separate(self):
        import stack
        from unittest.mock import patch
        heads = self.command_chain(("temporary", "different"))[:4]
        base = self.git("rev-parse", "HEAD")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*len(heads)),
                             [range(i, i+1) for i in range(len(heads))])

    def test_hidden_working_manifest_cannot_select_command_checks(self):
        import stack
        from unittest.mock import patch
        heads = self.command_chain()
        base = self.git("rev-parse", "HEAD")
        manifest = "tools/project-inputs.json"
        original = (self.repo / manifest).read_bytes()
        self.git("update-index", "--assume-unchanged", manifest)
        (self.repo / manifest).write_text("{}")
        self.assertEqual(self.git("status", "--porcelain"), "")
        selected = []
        original_checks = stack.command_checks
        def inspect(*args, **kwargs):
            trusted = kwargs["trusted"]
            self.assertNotEqual(trusted, self.repo)
            self.assertEqual((trusted / manifest).read_bytes(), original)
            selected.append(args[1])
            return original_checks(*args, **kwargs)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env), patch.object(
                stack, "command_checks", inspect):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*len(heads)),
                             [range(len(heads))])
        self.assertTrue(selected)

    def test_nine_commands_share_a_gate_through_merge_command(self):
        heads = self.command_chain()
        self.land_chain(True, heads)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 1)
        # Changing a shell command also changes both shell source probes.
        # Those two compare both versions. Project scenarios still run once.
        self.assert_jobs(1, compare_shell=True)
        local = [row[6:] for row in self.log.read_text().splitlines() if row.startswith("local ")]
        self.assertEqual(local, [])

    def assert_jobs(self, count, *, compare_shell=False, compare_all=False, compare_nontext=False):
        import runpy
        lines = self.log.read_text().splitlines()
        checks = runpy.run_path(self.env["REAL_CHECK"])
        self.assertCountEqual([row[9:] for row in lines if row.startswith("scenario ")],
                              ["files", *checks["WAYS"]] * count)
        inventory = runpy.run_path(str(Path(__file__).with_name("faults.py")))["FAULTS"]
        extra = [key for key, fault in inventory.items()
                 if compare_all or (compare_shell and fault[0] in checks["SHELL_PROBES"])
                 or (compare_nontext and fault[0] not in checks["TEXT_PROBES"])]
        self.assertCountEqual([row[9:] for row in lines if row.startswith("mutation ")],
                              list(inventory) * count + extra)

    def test_pair_links_after_its_single_shared_gate(self):
        self.land_chain(False, self.integration_heads(2))
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 1)

    def test_only_plain_guides_can_rely_on_reference_checks_for_repeated_edits(self):
        import integration_gate
        for path in ("templates/agents/reviewer.md", ".agents/skills/test/SKILL.md",
                     ".claude/skills/test/SKILL.md", "templates/review/lib/prompts/demo.md",
                     "README.md", "requirements/intent.md"):
            with self.subTest(path=path):
                planned = integration_gate.integration_batches(
                    [({path}, {path})] * 2, checked_locally=[{path}] * 2)
                expected = ([range(2)] if path in ("README.md", "requirements/intent.md")
                            else [range(1), range(1, 2)])
                self.assertEqual(list(planned), expected)

    def test_repaired_prompt_cannot_conceal_a_broken_installation(self):
        prompt = ".agents/skills/example/SKILL.md"
        self.integration_heads(2, documents=[prompt])
        self.env["OBSERVED_PROMPT"] = prompt
        self.git("checkout", "-qb", "prompt")
        path = self.repo / prompt
        heads = []
        for message in ("BROKEN", "restored"):
            path.write_text(message + "\n")
            self.commit(message)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.land_chain(True, heads, rejected=True, error="invalid installed prompt",
                        completed_reports=["report task 1"])

    def test_independent_documents_and_unit_module_share_one_tip(self):
        docs = ("README.md", "requirements/intent.md", ".agents/skills/example/SKILL.md",
                "templates/agents/reader.md")
        self.land_chain(True, self.integration_heads(5, documents=docs))
        lines = self.log.read_text().splitlines()
        self.assertEqual(lines.count("gate"), 1)
        self.assertEqual([row for row in lines if row.startswith("report ")], ["report task 5"])
        import runpy
        checks = runpy.run_path(self.env["REAL_CHECK"])
        inventory = runpy.run_path(str(Path(__file__).with_name("faults.py")))["FAULTS"]
        # Prose alone does not change any command in these documents.
        self.assertFalse(any(row.startswith("local ") for row in lines))
        # The installed agent and skill are project inputs. Compare their
        # two versions once each. The shell scripts themselves did not change.
        extra = [name for name, fault in inventory.items() if fault[0] not in checks["SHELL_PROBES"]]
        self.assertCountEqual([row[9:] for row in lines if row.startswith("mutation ")],
                              list(inventory) + extra)
        self.assertCountEqual([row[9:] for row in lines if row.startswith("scenario ")],
                              ["files", *checks["WAYS"]])

    def test_document_pair_cannot_hide_a_broken_intermediate_agreement(self):
        import stack
        from unittest.mock import patch
        docs = ("README.md", "requirements/intent.md")
        (self.repo / "tools/test_agreement.py").write_text(
            "from pathlib import Path\nimport unittest\n"
            "class Agreement(unittest.TestCase):\n"
            "    def test_match(self):\n"
            "        root = Path(__file__).resolve().parents[1]\n"
            "        self.assertEqual((root / 'README.md').read_text(), "
            "(root / 'requirements/intent.md').read_text())\n")
        heads = self.integration_heads(2, documents=docs)
        base = self.git("rev-parse", "HEAD")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(base, heads, [self.result]*2)
            self.assertIn("test_agreement", failure.exception.cmd)

    def ranges_with_link(self, link, target):
        import stack
        from unittest.mock import patch
        link.parent.mkdir(parents=True, exist_ok=True)
        link.symlink_to(target)
        self.commit("add link")
        heads = self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            return stack.integration_ranges(base, heads, [self.result]*2)

    def check_library_suffix(self, program, share, name="templates/review/lib/independent.sh"):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        if name == "helper.py":
            (self.repo / name).write_text("pass\n")
            self.commit("existing helper")
        start = self.git("rev-parse", "HEAD")
        (self.repo / name).write_text(program)
        self.commit("library change")
        heads = [self.git("rev-parse", "HEAD")]
        for i in range(2):
            with (self.repo / f"tools/test_item{i}.py").open("a") as out:
                out.write("class Case(unittest.TestCase):\n    def test_step(self): pass\n")
            self.commit(str(i))
            heads.append(self.git("rev-parse", "HEAD"))
        for base, items in [(start, heads), (heads[0], heads[1:])]:
            self.git("checkout", "-q", "--detach", base)
            with self.subTest(length=len(items)), patch.object(stack, "ROOT", self.repo), \
                    patch.dict(os.environ, self.env):
                groups = [range(i, i+1) for i in range(len(items))]
                if share:
                    groups[-2:] = [range(len(items)-2, len(items))]
                self.assertEqual(stack.integration_ranges(base, items, [self.result]*len(items)), groups)

    def test_interpreted_helper_invalidates_the_reader_inventory(self):
        self.check_library_suffix("from pathlib import Path\nprint(list(Path('tools').glob('test_*')))\n",
                                  False, "helper.py")

    def test_isolated_version_preserves_the_next_batch(self):
        self.check_library_suffix("9.8.7\n", True, "VERSION")

    def test_changed_installer_cannot_authorize_the_next_batch(self):
        self.check_library_suffix("cat tools/test_item*.py\n", False, "update.sh")

    def test_literal_library_preserves_independent_tests_before_and_after_merge(self):
        self.check_library_suffix("echo ready\n", True)

    def test_library_reader_keeps_tests_separate_before_and_after_merge(self):
        self.check_library_suffix('echo "$(cat tools/test_item*.py)"\n', False)

    def test_external_link_cannot_support_a_shared_result(self):
        self.assertEqual(self.ranges_with_link(self.repo / "alias", "../outside"),
                         [range(1), range(1, 2)])

    def test_standard_skill_link_still_shares_a_tip(self):
        skill = self.repo / ".agents/skills/example"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text("Example")
        self.assertEqual(self.ranges_with_link(self.repo / ".claude/skills/example",
                                               "../../.agents/skills/example"), [range(2)])

    def test_document_edits_with_unchanged_scenario_inputs_share_one_tip(self):
        import stack
        from unittest.mock import patch
        docs = ("README.md", "requirements/intent.md") * 2
        heads = self.integration_heads(len(docs), documents=docs)
        base = self.git("rev-parse", "HEAD")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*4), [range(4)])

    def test_new_guides_in_new_folders_share_one_tip(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(0)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "series")
        heads = []
        for name in ("help/setup/start.md", "notes/help.md"):
            path = self.repo / name
            path.parent.mkdir(parents=True)
            path.write_text("# Guide\n")
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*2), [range(2)])

    def test_audited_reference_checks_preserve_independent_document_paths(self):
        import stack
        root = Path(__file__).resolve().parents[1]
        self.assertFalse(stack.shared_data_reader(root, {"templates/example/README.md"}))
        self.assertFalse(stack.shared_data_reader(root, {"AGENTS.md"}))
        self.assertTrue(stack.shared_data_reader(root, {"tools/README.md"}))
        self.assertTrue(stack.shared_data_reader(root, {"AGENTS.md", "PLAN.md"}))

    def test_only_audited_root_readme_can_share_with_language_notes(self):
        import stack
        from unittest.mock import patch
        root = Path(__file__).resolve().parents[1]
        with patch.object(stack, "ROOT", root):
            self.assertFalse(stack.shared_data_reader(root, {"README.md", "standards/kotlin.md"}))
            self.assertTrue(stack.shared_data_reader(root, {"tools/README.md"}))
            for name in ("whole-way.py", "integration_gate.py", "faults.py"):
                shutil.copy2(root / "tools" / name, self.repo / "tools" / name)
            with (self.repo / "tools/whole-way.py").open("a") as reader:
                reader.write("\nprint(Path('README.md').read_text())\n")
            self.assertTrue(stack.shared_data_reader(self.repo, {"README.md"}))

    def test_computed_file_presence_is_shared_input(self):
        import stack
        tools = self.repo / "tools"
        for name in ("integration_gate.py", "faults.py"):
            shutil.copy2(Path(__file__).with_name(name), tools)
        for probe in ("Path(name).is_file()", "Path(name).stat()", "os.path.exists(name)",
                      "getattr(Path(name), action)()", "os.path.isdir(name)"):
            with self.subTest(probe=probe):
                (tools / "whole-way.py").write_text(
                    "import os\nfrom pathlib import Path\n"
                    "def inspect_file(name, action): return " + probe + "\n")
                self.assertTrue(stack.shared_data_reader(self.repo, {"guides/a.md"}))

    def test_indirect_references_to_file_queries_are_shared(self):
        import stack
        tools = self.repo / "tools"
        for name in ("integration_gate.py", "faults.py"):
            shutil.copy2(Path(__file__).with_name(name), tools)
        for probe in ("present = Path.exists", "present = os.path.isfile", "fetch = open",
                      "checks = [Path.is_dir]", "def check(path, read=Path.read_text): return read(path)"):
            with self.subTest(probe=probe):
                (tools / "whole-way.py").write_text("import os\nfrom pathlib import Path\n" + probe + "\n")
                self.assertTrue(stack.shared_data_reader(self.repo, {"guides/a.md"}))

    def test_unreviewed_data_reader_is_not_independent(self):
        import stack
        tools = self.repo / "tools"
        for name in ("integration_gate.py", "faults.py"):
            shutil.copy2(Path(__file__).with_name(name), tools)
        for code in ("import io\ndef check(path): return io.FileIO(path).read()",
                     "import plugin\ndef check(path): return plugin.compare(path)"):
            with self.subTest(code=code):
                (tools / "whole-way.py").write_text(code)
                self.assertTrue(stack.shared_data_reader(self.repo, {"guides/a.md"}))

    def test_imported_comparison_reads_both_guides(self):
        import stack
        tools = self.repo / "tools"
        for name in ("integration_gate.py", "faults.py"):
            shutil.copy2(Path(__file__).with_name(name), tools)
        (tools / "whole-way.py").write_text("from comparison import check\ncheck()\n")
        (tools / "comparison.py").write_text(
            "from pathlib import Path\ndef check():\n"
            "    assert Path('start.md').read_text() == Path('end.md').read_text()\n")
        for path in ("start.md", "end.md"):
            self.assertTrue(stack.shared_data_reader(self.repo, {path}))

    def test_guides_outside_standard_directories_share_the_tip(self):
        self.check_guides(("guides/start.md", "notes/help.md"), False)

    def test_valid_reader_audit_without_commands_can_share_guides(self):
        self.check_guides(("README.md", "requirements/intent.md"), True)

    def check_guides(self, docs, empty):
        import stack
        from unittest.mock import patch
        heads = self.integration_heads(2, documents=docs, no_commands=empty)
        base = self.git("rev-parse", "HEAD")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*2), [range(2)])

    def test_empty_command_audit_allows_independent_local_modules(self):
        import stack
        from unittest.mock import patch
        heads = self.integration_heads(2, no_commands=True)
        base = self.git("rev-parse", "HEAD")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*2), [range(2)])

    def test_broken_command_audit_cannot_approve_independent_local_modules(self):
        import stack
        from unittest.mock import patch
        heads = self.integration_heads(2, no_commands=True)
        base = self.git("rev-parse", "HEAD")
        (self.repo / "tools/project-inputs.json").write_text("invalid")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*2),
                             [range(1), range(1, 2)])

    def test_multiline_alias_is_a_transitive_dependency(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / "tools"
            tools.mkdir()
            for name in ("beta", "gamma"):
                (tools / (name + ".py")).write_text("value = 1")
            (tools / "test_answer.py").write_text("import alpha as subject")
            for expression in ("import gamma, " + chr(92) + "\n    beta as second",
                               "from beta import (\n    value as second,\n)"):
                (tools / "alpha.py").write_text(expression)
                self.assertIn("tools/test_answer.py", set(stack.command_checks(root, tools / "beta.py")))

    def test_command_can_acquire_a_dependency_during_the_batch(self):
        import stack
        import integration_gate
        from unittest.mock import patch
        self.integration_heads(2)
        tools = self.repo / "tools"
        commands = {"tools/" + name + ".py" for name in ("alpha", "beta", "gamma")}
        for name in commands:
            (self.repo / name).write_text("value = 0\n")
        (tools / "test_answer.py").write_text(
            "import unittest, alpha\nclass Answer(unittest.TestCase):\n"
            "    def test_answer(self): self.assertEqual(alpha.value, 0)\n")
        spec = dict(standalone=sorted(commands), readers=integration_gate.scenario_signature(self.repo, commands))
        (tools / "project-inputs.json").write_text(json.dumps(spec))
        self.commit("audit")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "coupled")
        heads = []
        for name, source in [("alpha", "import beta, gamma\nvalue = beta.value - gamma.value"),
                             ("beta", "value = 1"), ("gamma", "value = 1")]:
            (tools / (name + ".py")).write_text(source + "\n")
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(base, heads, [self.result]*3)
            self.assertIn("test_answer", failure.exception.cmd)

    def test_local_data_and_process_metadata_are_not_other_scripts(self):
        import stack
        for source in (b"from decimal import Decimal; x = Decimal(1)", b"open('one.txt').read()", b"Path('case.yaml').read_text()",
                       b"import os, sys; info = os.name, sys.version",
                       b"from pathlib import Path; p = Path(__file__); label = p.name"):
            with self.subTest(source=source):
                self.assertFalse(stack.computed_import(source))
        for source in (b"from unittest import mock; mock.patch.dict('ex' + name, {})",
                       b"import unittest; unittest.TestLoader().loadTestsFromName(name)",
                       b"loader = __builtins__['__import__']; loader(name)",
                       b"from unittest import defaultTestLoader as suite; suite.discover(folder)",
                       b"import linecache; linecache.getline(name, 1)",
                       b"from tokenize import open as reader; reader(name)",
                       b"import os; loader = os.path; loader.getsize(name)"):
            with self.subTest(source=source):
                self.assertTrue(stack.computed_import(source))
        self.assertFalse(stack.shell_reads_inputs(b"echo ok\n"))
        self.assertTrue(stack.shell_reads_inputs(b'echo "$(cat data)"\n'))

    def test_multiple_additions_preserve_independent_suffix(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "paired-tools")
        tools = self.repo / "tools"
        for name in ("left_export", "right_export"):
            (tools / (name + ".py")).write_text("value = 1\n")
            (tools / ("test_" + name + ".py")).write_text(
                f"import unittest, {name}\nclass Check(unittest.TestCase):\n"
                f"    def test_value(self): self.assertEqual({name}.value, 1)\n")
        self.commit("paired utilities")
        heads = [self.git("rev-parse", "HEAD")]
        for number in range(2):
            (tools / f"test_suffix{number}.py").write_text(
                "import unittest\nclass Check(unittest.TestCase):\n"
                "    def test_suffix(self): self.assertEqual(1, 1)\n")
            self.commit(str(number))
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*3), [range(3)])

    def test_independent_library_commands_share_but_a_consumer_starts_a_new_batch(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "library-tools")
        lib = self.repo / "templates/review/lib"
        heads = []
        for name, body in (("export_left", "value = 1"), ("export_right", "value = 2"),
                           ("combined_export", "from export_left import value")):
            (lib / (name + ".py")).write_text(body + "\n")
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*3),
                             [range(2), range(2, 3)])

    def test_independent_shell_additions_stop_sharing_at_the_first_reader(self):
        self.check_shell_additions(0o644)

    def test_executable_shell_additions_keep_the_reader_boundary(self):
        self.check_shell_additions(0o755)

    def check_shell_additions(self, mode):
        import stack
        from unittest.mock import patch
        self.command_chain(count=0)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "more-commands")
        heads = []
        common = '. "$LIB_DIR/common.sh"\nnames_next_step\n'
        for name, body in (("templates/review/lib/alpha-report.sh", common + "echo alpha"),
                           ("tools/beta-export.sh", "echo beta"),
                           ("templates/review/lib/combined.sh", common + 'source "$LIB_DIR/alpha-report.sh"')):
            (self.repo / name).write_text("#!/bin/bash\n" + body + "\n")
            (self.repo / name).chmod(mode)
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*3),
                             [range(2), range(2, 3)])

    def test_new_library_command_cannot_shadow_an_existing_module_launch(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            parent, child = Path(tmp, "before"), Path(tmp, "after")
            lib = Path("templates/review/lib")
            for root in (parent, child):
                (root / lib).mkdir(parents=True)
            key = (lib / "external_tool.py").as_posix()
            (child / key).write_text("print(1)\n")
            def readers(root):
                return {"existing"} if root == parent else {"existing", key}
            for caller, command in (("job.sh", "python3 -m external_tool"),
                                    ("job.py", "import external_tool")):
                path = parent / lib / caller
                path.write_text(command + "\n")
                with self.subTest(caller=caller):
                    self.assertFalse(stack.standalone_addition({key}, parent, child, readers))
                path.unlink()

    def test_interdependent_new_commands_are_not_standalone(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            child = Path(tmp)
            (child / "tools").mkdir()
            paths = {"tools/first_export.py", "tools/second_export.py"}
            (child / "tools/first_export.py").write_text("import second_export\n")
            (child / "tools/second_export.py").write_text("value = 1\n")
            original = {"tools/other.py"}
            def commands(folder):
                return original | paths if folder == child else original
            self.assertFalse(stack.standalone_addition(paths, self.repo, child, commands))

    def test_trace_command_imports_without_linking_unrelated_steps(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            first, second, helper, last = ["tools/" + name + ".py" for name in
                                           ("one", "two", "bridge", "last")]
            prior = {first, second}
            (root / helper).write_text("import one as source")
            (root / last).write_text("from bridge import source")
            (root / first).write_text("import bridge")
            commands = prior | {helper, last}
            self.assertEqual(stack.prior_inputs(root, {last}, commands, prior), {first})
            (root / last).write_text("import importlib; importlib.import_module(name)")
            self.assertEqual(stack.prior_inputs(root, {last}, commands, prior), prior)

    def test_new_consumer_separates_its_provider_before_dispatch(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "dependent-tools")
        heads = []
        for name, body in (("batch_alpha_provider", "value = 1"), ("batch_beta_independent", "value = 3"),
                           ("batch_gamma_consumer", "from batch_alpha_provider import value as inherited")):
            (self.repo / "tools" / (name + ".py")).write_text(body + "\n")
            self.commit("add " + name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*3),
                             [range(2), range(2, 3)])

    def test_new_commands_with_their_own_tests_share_a_tip(self):
        self.command_pair(None, [range(2)])

    def test_independent_guides_preserve_command_sharing(self):
        self.command_pair("{}.md", [range(2)])

    def test_locally_checked_guide_preserves_command_sharing(self):
        self.command_pair("guide.md", [range(2)])

    def test_shared_installed_prompt_keeps_command_transitions_separate(self):
        self.command_pair("templates/review/lib/guide.md", [range(1), range(1, 2)])

    def command_pair(self, guide, expected):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "add-tools")
        heads = []
        for name in ("left_export", "right_export"):
            (self.repo / "tools" / (name + ".py")).write_text("value = 1\n")
            (self.repo / "tools" / ("test_" + name + ".py")).write_text(
                f"import unittest, {name}\nclass Check(unittest.TestCase):\n"
                f"    def test_value(self): self.assertEqual({name}.value, 1)\n")
            if guide:
                (self.repo / guide.format(name)).write_text(name + "\n")
            self.commit("add " + name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*2), expected)

    def test_new_test_follows_the_command_across_a_shared_run(self):
        import stack
        import integration_gate
        from unittest.mock import patch
        self.integration_heads(2)
        command = "tools/example.py"
        script = self.repo / command
        script.write_text("answer = 1\n")
        # Keep the reviewed driver hashes when declaring the standalone command.
        # Removing them changes test discovery in the copied integration driver.
        spec = json.loads((self.repo / "tools/project-inputs.json").read_text())
        spec.update(standalone=[command], readers=integration_gate.scenario_signature(self.repo, {command}))
        (self.repo / "tools/project-inputs.json").write_text(json.dumps(spec))
        self.commit("audit")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "mixed")
        path = self.repo / "tools/test_example.py"
        path.write_text("import unittest\nfrom pathlib import Path\n"
                        "class Command(unittest.TestCase):\n"
                        "    def test_command(self):\n"
                        "        self.assertNotIn('broken', Path(__file__).with_name('example.py').read_text())\n")
        self.commit("new test")
        heads = [self.git("rev-parse", "HEAD")]
        for value in ("2", "'broken'"):
            script.write_text(f"answer = {value}\n")
            self.commit("change command")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with patch.object(stack, "check_modules", wraps=stack.check_modules) as runs:
                self.assertEqual(stack.integration_ranges(base, heads[:2], [self.result]*2), [range(2)])
                self.assertEqual(runs.call_count, 2)
            with self.assertRaises(subprocess.CalledProcessError):
                stack.integration_ranges(base, heads, [self.result]*3)

    def test_existing_shell_check_cannot_be_weakened_after_a_broken_command(self):
        self.hidden_command_failure("example.sh", "test-example.sh", "exit 0", "exit 1",
                                    'bash tools/example.sh', 'true')

    def test_existing_import_cannot_be_weakened_after_a_broken_command(self):
        test = ("import example, unittest\nclass Check(unittest.TestCase):\n"
                "    def test_answer(self): self.assertEqual(example.answer, 1)\n")
        self.hidden_command_failure("example.py", "test_example.py", "answer = 1", "answer = 0",
                                    test, test.replace("answer, 1", "answer, 0"))

    def test_import_through_helper_cannot_hide_a_broken_command(self):
        (self.repo / "tools/adapter.py").write_text("from exporter import answer")
        test = ("import adapter, unittest\nclass Check(unittest.TestCase):\n"
                "    def test_answer(self): self.assertEqual(adapter.answer, 1)\n")
        self.hidden_command_failure("exporter.py", "test_export.py", "answer = 1", "answer = 0",
                                    test, test.replace("answer, 1", "answer, 0"))

    def test_test_loading_commands_by_path_must_run_for_each_edit(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / "tools"
            tools.mkdir()
            reader = tools / "test_reader.py"
            for operation in ("runpy.run_path(str(p))", "load(p)", "p.read_text()"):
                reader.write_text("import runpy\nfrom runpy import run_path as load\n"
                                  f"values = [{operation} for p in root.glob('part*.py')]")
                for name in ("parta.py", "partb.py"):
                    command = tools / name
                    command.write_text("value = 1")
                    with self.subTest(operation=operation, name=name):
                        self.assertIn("tools/test_reader.py", list(stack.command_checks(root, command)))

            reader.write_text('data = [Path(f"part{n}.py").read_text() for n in "ab"]')
            for name in ("parta.py", "partb.py"):
                self.assertIn("tools/test_reader.py", list(stack.command_checks(root, tools / name)))

    def test_computed_loader_covers_test_modules_and_aliases(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / "tools"
            tools.mkdir()
            reader = tools / "test_reader.py"
            for prefix in ("", "test_"):
                command = tools / (prefix + "parta.py")
                command.write_text("value = 1")
                for loader in ("importlib.import_module", "load"):
                    reader.write_text("import importlib\nload = importlib.import_module\n"
                                      f"values = [{loader}('{prefix}part' + n) for n in ('a', 'b')]")
                    with self.subTest(prefix=prefix, loader=loader):
                        self.assertIn("tools/test_reader.py", list(stack.command_checks(root, command)))

    def test_indirect_subprocess_is_a_command_reader(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            tools = root / "tools"
            tools.mkdir()
            (tools / "test_reader.py").write_text(
                'import subprocess as sp\nvalues = [sp.check_output(["python", "-m", "part" + n]) for n in "ab"]')
            for name in ("parta.py", "partb.py"):
                self.assertIn("tools/test_reader.py", list(stack.command_checks(root, tools / name)))

    def test_audited_command_shares_with_independent_module(self):
        import integration_gate
        import stack
        command, module = {"templates/review/lib/ready_tasks.py"}, {"tools/test_fresh.py"}
        steps = [(command, command), (module, module)]
        batches = integration_gate.integration_batches
        self.assertEqual(list(batches(steps, [set(), set()])), [range(1), range(1, 2)])
        self.assertEqual(list(batches(steps, [command, set()])), [range(2)])
        self.assertEqual(list(batches(steps * 2, [command, set()] * 2)), [range(2), range(2, 4)])

    def test_shell_options_read_no_project_inputs(self):
        import stack
        self.assertFalse(stack.shell_reads_inputs(b"set -euo pipefail\ntrue\n"))
        self.assertTrue(stack.shell_reads_inputs(b"set -euo pipefail; cat data\n"))

    def test_a_later_document_must_not_repair_a_workflow(self):
        import integration_gate
        workflow, guide = {"templates/review/lib/review.sh"}, {"README.md"}
        steps = [(workflow, {"project"}), (guide, guide)]
        self.assertEqual(list(integration_gate.integration_batches(steps, [set(), guide])),
                         [range(1), range(1, 2)])
        self.assertEqual(list(integration_gate.integration_batches(steps[::-1], [guide, set()])),
                         [range(1), range(1, 2)])

    def test_shell_glob_catches_a_transient_command_failure(self):
        self.transient_command_failure(shell=True)

    def test_unchanged_dynamic_test_catches_a_transient_command_failure(self):
        self.transient_command_failure(shell=False)

    def transient_command_failure(self, shell):
        import stack
        import integration_gate
        from unittest.mock import patch
        self.integration_heads(2)
        tools = self.repo / "tools"
        (tools / "test_dynamic.py").write_text(
            "import unittest, importlib\nclass Check(unittest.TestCase):\n"
            "    def test_pair(self):\n"
            "        values = [importlib.import_module('part' + n).value for n in ('a', 'b')]\n"
            "        self.assertEqual(*values)\n")
        if shell:
            (tools / "test_dynamic.py").unlink()
            (tools / "test-pair.sh").write_text('set -- tools/part*.py\ncmp "$1" "$2"\n')
        commands = [tools / name for name in ("parta.py", "partb.py")]
        for path in commands:
            path.write_text("value = 1")
        names = integration_gate.command_inputs(self.repo)
        readers = integration_gate.scenario_signature(self.repo, names)
        (tools / "project-inputs.json").write_text(json.dumps(dict(readers=readers)))
        self.commit("audit")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "linked")
        heads = []
        for path in commands:
            path.write_text("value = 2")
            self.commit(path.name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError):
                stack.integration_ranges(base, heads, [self.result]*2)

    def test_command_restoration_does_not_hide_deletion(self):
        self.restored_command(False)

    def test_command_restoration_does_not_hide_replacement(self):
        self.restored_command(True)

    def restored_command(self, replace):
        import stack, integration_gate
        from unittest.mock import patch
        self.integration_heads(2)
        tools = self.repo / "tools"
        command = tools / "printer.py"
        command.write_text("answer = 1")
        (tools / "test-print.sh").write_text("test -f tools/printer.py && test ! -L tools/printer.py\n")
        names = integration_gate.command_inputs(self.repo)
        readers = integration_gate.scenario_signature(self.repo, names)
        (tools / "project-inputs.json").write_text(json.dumps(dict(readers=readers)))
        self.assertIn("tools/printer.py", integration_gate.standalone_commands(self.repo))
        self.commit("audit")
        base = self.git("rev-parse", "HEAD")
        command.unlink()
        if replace:
            command.symlink_to("stack.py")
        self.commit("remove regular command")
        heads = [self.git("rev-parse", "HEAD")]
        if replace:
            command.unlink()
        command.write_text("answer = 1")
        self.commit("restore")
        heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(base, heads, [self.result]*2)
            self.assertIn("tools/test-print.sh", failure.exception.cmd)

    def test_dynamic_import_cannot_hide_a_broken_command(self):
        test = ("import unittest, importlib\nclass Check(unittest.TestCase):\n"
                "    def test_answer(self): self.assertEqual(importlib.import_module('ex'+'porter').answer, 1)\n")
        self.hidden_command_failure("exporter.py", "test_export.py", "answer = 1", "answer = 0",
                                    test, test.replace("answer, 1", "answer, 0"))

    def test_test_module_imports_separate_batches(self):
        import stack
        from unittest.mock import patch
        heads = self.integration_heads(2)
        self.git("checkout", "-qb", "coupled", heads[0])
        (self.repo / "tools/test_item1.py").write_text("import test_item0")
        self.commit("depends")
        heads[1] = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            batches = stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*2)
        self.assertEqual([len(batch) for batch in batches], [1, 1])

    def test_public_chain_refuses_missing_middle_comparison(self):
        self.land_chain(True, self.integration_heads(3), rejected=True, missing_proof=2,
                        error="missing or incomplete independent comparison")

    def test_public_incompatible_chain_refuses_missing_comparison(self):
        self.land_chain(True, self.integration_heads(3, repeat=1), rejected=True, missing_proof=1,
                        error="missing or incomplete independent comparison")

    def hidden_command_failure(self, name, test, before, after, strict, weak):
        import stack
        import integration_gate
        from unittest.mock import patch
        self.integration_heads(2)
        tool = self.repo / "tools" / name
        case = self.repo / "tools" / test
        tool.write_text(before)
        case.write_text(strict)
        commands = integration_gate.command_inputs(self.repo)
        self.assertIn("tools/" + name, commands)
        readers = integration_gate.scenario_signature(self.repo, commands)
        (self.repo / "tools/project-inputs.json").write_text(json.dumps(dict(readers=readers)))
        self.commit("audit")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "masked")
        heads = []
        for path, data in ((tool, after), (case, weak)):
            path.write_text(data)
            self.commit(path.name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError):
                stack.integration_ranges(base, heads, [self.result]*2)

    def test_later_report_cannot_explain_earlier_loss(self):
        heads = self.integration_heads(2, remove_case=True)
        self.land_chain(True, heads, rejected=True,
                        reports=["no reason", "original — moved to another suite"],
                        error="restore missing self-test checks")

    def test_standalone_shell_checks_share_and_expose_a_hidden_failure(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "shell-tests")
        heads = []
        for name, code in (("first", 0), ("second", 0), ("third", 1), ("third", 0)):
            path = self.repo / "tools" / f"test-{name}.sh"
            path.write_text(f"#!/bin/bash\nexit {code}\n")
            path.chmod(0o755)
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with patch.object(stack, "check_modules", wraps=stack.check_modules) as runs:
                self.assertEqual(stack.integration_ranges(base, heads[:2], [self.result]*2), [range(2)])
                self.assertEqual([sorted(c.args[1]) for c in runs.call_args_list],
                                 [["tools/test-first.sh"], ["tools/test-first.sh", "tools/test-second.sh"]])
            with self.assertRaises(subprocess.CalledProcessError):
                stack.integration_ranges(base, heads, [self.result]*4)

    def test_middle_step_breaks_earlier_shell_check(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "shell-cross")
        heads = []
        for name in ("first", "second", "third"):
            path = self.repo / "tools" / f"test-{name}.sh"
            code = "test ! -e tools/test-second.sh || test -e tools/test-third.sh" if name == "first" else "true"
            path.write_text(f"#!/bin/bash\n{code}\n")
            path.chmod(0o755)
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError):
                stack.integration_ranges(base, heads, [self.result]*3)

    def test_middle_failure_never_submits(self):
        self.land_chain(True, self.integration_heads(3, bad=1), rejected=True)

    def test_workflow_edit_keeps_local_command_tests_on_middle_step(self):
        import integration_gate
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        command = self.repo / "tools/send.py"
        command.write_text("answer = 1\n")
        (self.repo / "tools/test_send.py").write_text(
            "import unittest, send\nclass Check(unittest.TestCase):\n"
            "    def test_send(self): self.assertEqual(send.answer, 1)\n")
        commands = integration_gate.command_inputs(self.repo)
        readers = integration_gate.scenario_signature(self.repo, commands)
        (self.repo / "tools/project-inputs.json").write_text(json.dumps(dict(readers=readers)))
        self.commit("audit")
        self.assertIn("tools/send.py", integration_gate.standalone_commands(self.repo))
        base = self.git("rev-parse", "HEAD")
        with (self.repo / "templates/review/lib/common.sh").open("a") as out:
            out.write("\n# workflow edit\n")
        self.commit("change workflow")
        heads = [self.git("rev-parse", "HEAD")]
        for value in (2, 1):
            command.write_text(f"answer = {value}\n")
            self.commit(f"answer {value}")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(base, heads, [self.result]*3)
            self.assertIn("test_send", failure.exception.cmd)

    def scoped_workflows(self, *, second=None, target="publish.sh", third=None, helper=False, companion=False,
                         indirect=False, dispatch=None, prior=False, caller=False, change_scope=False, repeat=False, stale=False, broken=False):
        import hashlib
        import integration_gate as gate
        self.integration_heads(2)
        tools = self.repo / "tools"
        script = "templates/review/lib/batch.sh"
        driver = tools / "whole-way.py"
        with driver.open("a") as out:
            out.write("""
if __name__ != "__main__":
    def try_way(root, folder, name):
        if name != "stops: joint failures":
            return real["try_way"](root, folder, name)
        with open(os.environ["LOG"], "a") as stream:
            print("intermediate", name, file=stream)
        return ["broken routing"] if "broken routing" in (Path(root)/"templates/review/lib/batch.sh").read_text() else []
""")
            if companion == "linked":
                out.write('def project_reader(): return Path(__file__).with_name("test_item0.py").read_text()\n')
            if indirect:
                out.write("""
if __name__ != "__main__":
    class World:
        def route(self):
            self.step("batch.sh")
    def helper(world):
        world.route()
    def second_caller(world):
        helper(world)
    WAYS = dict(WAYS, extra=second_caller)
    previous_trial = try_way
    def try_way(root, folder, name):
        if name == "extra":
            return ["indirect routing failure"]
        return previous_trial(root, folder, name)
""")
        manifest = tools / "project-inputs.json"
        spec = json.loads(manifest.read_text())
        spec["fixed_paths"]["tools/whole-way.py"] = hashlib.sha256(driver.read_bytes()).hexdigest()

        issue = self.issue_with_error_handler(self.repo / "templates/review/lib")
        spec["shell_readers"][issue.relative_to(self.repo).as_posix()] = (
            hashlib.sha256(issue.read_bytes()).hexdigest())

        pins = spec["shell_readers"]
        if helper:
            with (self.repo / script).open("a") as out:
                out.write('python3 -B "$LIB_DIR/route_helper.py"\n')
            pins[script] = hashlib.sha256((self.repo / script).read_bytes()).hexdigest()
            script = "templates/review/lib/route_helper.py"
            (self.repo / script).write_text("answer = 1\n")
            pins = spec["fixed_paths"]

        def refresh():
            pins[script] = hashlib.sha256((self.repo / script).read_bytes()).hexdigest()
            commands = gate.command_inputs(self.repo, reviewed=spec["fixed_paths"])
            signature = gate.scenario_signature(self.repo, commands, reviewed=spec["fixed_paths"])
            spec.update(readers=signature, independent_data=signature)

        refresh()
        spec["workflow_scenarios"] = {
            script: dict(callers=gate.scenario_signature(self.repo, {script}), ways=["stops: joint failures"])}
        import stack
        spec["launch_reviews"] = {script: stack.launch_inventory(
            self.repo, script, spec["workflow_scenarios"][script]["ways"], vars(gate))}
        if dispatch:
            path, body = dispatch
            with (self.repo / path).open("a") as out:
                out.write(body)
            for section in ("fixed_paths", "shell_readers"):
                if path in spec[section]:
                    spec[section][path] = hashlib.sha256((self.repo / path).read_bytes()).hexdigest()
            refresh()
            spec["workflow_scenarios"][script]["callers"] = gate.scenario_signature(self.repo, {script})
        if prior or caller:
            manifest.write_text(json.dumps(spec))
            self.commit("first reviewed inventory")
            key = "templates/review/lib/publish.sh" if caller else script
            with (self.repo / key).open("a") as out:
                out.write("# previous stack landed\n")
            spec["shell_readers"][key] = hashlib.sha256((self.repo / key).read_bytes()).hexdigest()
            refresh()
        manifest.write_text(json.dumps(spec))
        self.commit("audit the scenario that exercises routing")
        self.git("checkout", "-qb", "routing")
        with (self.repo / script).open("a") as out:
            out.write("# broken routing\n" if broken else "# routing revision\n")
        if companion:
            test = tools / ("test_new.py" if companion == "new" else "test_item0.py")
            with test.open("a") as out:
                out.write("import unittest\nclass Companion(unittest.TestCase):\n"
                          f"    def test_command(self): self.assertTrue({companion != 'broken'})\n")
        if not stale:
            refresh()
        if change_scope:
            spec["workflow_scenarios"][script]["ways"] = ["the base moves"]
        manifest.write_text(json.dumps(spec))
        self.commit("change routing")
        heads = [self.git("rev-parse", "HEAD")]
        def change(name):
            with (self.repo / name).open("a") as out:
                out.write("# command revision\n")
            for group in ("shell_readers", "fixed_paths"):
                if name in spec[group]:
                    spec[group][name] = hashlib.sha256((self.repo / name).read_bytes()).hexdigest()

        name = script if repeat else "templates/review/lib/" + target
        change(name)
        if second:
            refresh()
            if second == "policy":
                spec["workflow_scenarios"][script]["ways"] = ["the base moves"]
            if second == "stale":
                spec["shell_readers"][name] = "0"*64
            manifest.write_text(json.dumps(spec))
        if companion == "broken":
            test.write_text(test.read_text().replace("self.assertTrue(False)", "self.assertTrue(True)"))
        self.commit("next change")
        heads.append(self.git("rev-parse", "HEAD"))
        if third:
            change("templates/review/lib/" + third)
            refresh()
            manifest.write_text(json.dumps(spec))
            self.commit("third command")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        return heads

    def workflow_with_local_steps(self, names):
        first = self.scoped_workflows()[0]
        self.git("checkout", "-qb", "local-steps", first)
        heads = [first]
        for name in names:
            with (self.repo / name).open("a") as out:
                out.write("\n# Clarification.\n")
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        return heads

    def test_scope_stops_before_a_second_reader_or_installed_text(self):
        import stack
        for path, effect in (("second.md", "shared"), ("templates/review/lib/guide.md", "other"),
                             ("tools/foo.md", "integration data"), ("first.md", "other")):
            changes = [({"workflow"}, set(), set(), {"project"}),
                       ({"first.md"}, set(), {"first.md"}, {"shared", "unaudited reader"}),
                       ({path}, set(), {path}, {effect, "unaudited reader"})]
            plan = stack.workflow_batches([range(i, i+1) for i in range(3)], changes,
                                          {0: {"scenario"}}, [False]*4)
            self.assertEqual(plan, [range(2), range(2, 3)], path)

    def test_scoped_command_with_two_unit_steps(self):
        heads = self.workflow_with_local_steps(["tools/test_item0.py", "tools/test_item1.py"])
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("gate"), 1)
        self.assertEqual(rows.count("intermediate stops: joint failures"), 2)
        # As for one combined change, unchanged text inputs need one probe.
        self.assert_jobs(1, compare_nontext=True)

    def test_scoped_command_with_two_guides(self):
        import stack
        from unittest.mock import patch
        heads = self.workflow_with_local_steps(["README.md", "AGENTS.md"])
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            plan = stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*3)
        self.assertEqual(plan, [range(3)])
        self.assertEqual(self.log.read_text().splitlines().count("intermediate stops: joint failures"), 2)

    def test_scoped_command_cannot_skip_a_broken_middle_step(self):
        import stack
        from unittest.mock import patch
        heads = self.workflow_with_local_steps(["README.md", "tools/test_item0.py"])
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env), patch.object(
                stack, "check_workflow", side_effect=[None, SystemExit("middle failure")]):
            with self.assertRaisesRegex(SystemExit, "middle failure"):
                stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*3)

    def test_ignored_cache_and_nested_checkout_keep_the_shared_gate(self):
        heads = self.scoped_workflows()
        with (self.repo / ".git/info/exclude").open("a") as out:
            out.write("\n__pycache__/\nlocal-copy/\n")
        cache = self.repo / "templates/review/lib/__pycache__"
        cache.mkdir(exist_ok=True)
        (cache / "sample.pyc").write_bytes(b"ignored")
        nested = self.repo / "local-copy"
        self.git("init", "-q", str(nested))
        (nested / "launcher").write_text("exit 1")
        self.env["EXPECT_COMMITTED_BASE"] = str(self.repo)
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("gate"), 1)
        self.assertEqual(rows.count("intermediate stops: joint failures"), 1)
        self.assertTrue((nested / "launcher").is_file())
        self.assert_jobs(1, compare_all=True)

    def test_command_with_local_test_shares_gate(self):
        heads = self.scoped_workflows(second="valid", companion=True)
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("gate"), 1)
        self.assertEqual(rows.count("intermediate stops: joint failures"), 1)
        self.assert_jobs(1, compare_all=True)

    def test_project_reader_keeps_companion_separate(self):
        import integration_gate
        self.assert_scoped_steps_separate(second="valid", companion="linked")
        self.assertIn("tools/test_item0.py", integration_gate.project_test_inputs(self.repo))

    def test_new_companion_runs_on_each_step(self):
        import stack
        from unittest.mock import patch
        heads = self.scoped_workflows(second="valid", companion="new")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env), \
                patch.object(stack, "check_modules", wraps=stack.check_modules) as modules:
            plan = stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*2)
        self.assertEqual(plan, [range(2)])
        self.assertEqual([call.args[0].name for call in modules.call_args_list
                          if "tools/test_new.py" in call.args[1]], ["0", "1"])

    def test_tip_cannot_repair_broken_companion(self):
        import stack
        from unittest.mock import patch
        heads = self.scoped_workflows(second="valid", companion="broken")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*2)
        self.assertIn("test_item0", failure.exception.cmd)

    def test_covered_command_after_suffix_replan(self):
        import stack
        from unittest.mock import patch
        heads = self.scoped_workflows(second="valid", repeat=True, third="publish.sh", companion=True)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env), \
                patch.object(stack, "plan_ranges", wraps=stack.plan_ranges) as planner:
            plan = stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*3)
        self.assertGreater(planner.call_count, 1)
        self.assertEqual(plan, [range(1), range(1, 3)])
        self.assertEqual(self.log.read_text().splitlines().count("intermediate stops: joint failures"), 1)

    def test_covered_middle_command_can_share_forward(self):
        heads = self.scoped_workflows(second="valid", repeat=True, third="publish.sh")
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("gate"), 2)
        self.assertEqual(rows.count("intermediate stops: joint failures"), 1)

    def test_covered_python_command_can_share_forward(self):
        heads = self.scoped_workflows(second="valid", helper=True)
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("gate"), 1)
        self.assertEqual(rows.count("intermediate stops: joint failures"), 1)

    def test_middle_refresh_finishes_covered_batch(self):
        heads = self.scoped_workflows(second="valid", third="review.sh")
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("gate"), 2)
        self.assertEqual(rows.count("intermediate stops: joint failures"), 1)

    def test_python_refresh_shares_tip(self):
        heads = self.scoped_workflows(second="valid", target="batch_decisions.py")
        self.land_chain(True, heads)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 1)
        # Neither command changed an option source read by the text probes.
        self.assertEqual(self.log.read_text().splitlines().count("intermediate stops: joint failures"), 1)
        self.assert_jobs(1, compare_nontext=True)

    def test_checker_refresh_is_not_a_command(self):
        self.assert_scoped_steps_separate(second="valid", target="selftest_groups.py")

    def test_refreshed_command_shares_tip(self):
        heads = self.scoped_workflows(second="valid")
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("gate"), 1)
        self.assertEqual(rows.count("intermediate stops: joint failures"), 1)
        self.assert_jobs(1, compare_all=True)

    def test_refreshed_command_keeps_policy_boundary(self):
        self.assert_scoped_steps_separate(second="policy")

    def test_refreshed_command_keeps_stale_boundary(self):
        self.assert_scoped_steps_separate(second="stale")

    def test_refreshed_command_keeps_overlap_boundary(self):
        self.assert_scoped_steps_separate(second="valid", repeat=True)

    def test_scoped_workflow_shares_the_full_tip(self):
        heads = self.scoped_workflows()
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("gate"), 1)
        self.assertEqual(rows.count("intermediate stops: joint failures"), 1)
        # Changing the installed project changes the fixture for every
        # fault. Compare both trees once, just as a single combined PR does.
        self.assert_jobs(1, compare_all=True)

    def test_later_stack_keeps_scope_after_command_refresh(self):
        heads = self.scoped_workflows(prior=True)
        self.land_chain(True, heads)
        rows = self.log.read_text().splitlines()
        self.assertEqual(rows.count("intermediate stops: joint failures"), 1)
        self.assert_jobs(1, compare_all=True)

    def test_later_stack_rechecks_scope_after_caller_change(self):
        self.assert_scoped_steps_separate(caller=True)

    def test_intermediate_faults_follow_their_scenarios(self):
        import stack
        from types import SimpleNamespace
        from unittest.mock import Mock
        from contextlib import nullcontext
        affected = ("changed", "script", "before", "after")
        other = ("other", "script", "before", "after")
        checks = dict(load=lambda *_: SimpleNamespace(FAULTS={"a": affected, "b": other}),
                      check_workers=lambda: {"worker": lambda: nullcontext(True)},
                      try_way=Mock(return_value=[]), prove=Mock(return_value=["a"]))
        with self.assertRaisesRegex(SystemExit, "broken intermediate"):
            stack.check_workflow(self.repo, checks, self.repo, {"changed"})
        checks["prove"].assert_called_once_with(str(self.repo), {"a": affected}, clean_ways={"changed"})

    def test_unlisted_indirect_caller_stops_the_stack(self):
        import stack
        from unittest.mock import patch
        heads = self.scoped_workflows(indirect=True)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaisesRegex(SystemExit, "indirect routing failure"):
                stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*2)

    def test_indirect_library_caller_and_registry(self):
        import stack
        from types import SimpleNamespace
        from unittest.mock import patch
        lib = self.repo / "templates/review/lib"
        lib.mkdir(parents=True, exist_ok=True)
        (self.repo / "update.sh").write_text("# update")
        (lib / "first.sh").write_text("bash second.sh")
        (lib / "second.sh").write_text("bash first.sh; bash target.sh")
        (lib / "target.sh").write_text("exit 0")
        registry = {"commands": ["first.sh"]}
        def direct(world):
            world.step("target.sh")
        def indirect(world):
            world.step(registry["commands"][0])
        def unrelated(world):
            world.step("other.sh")
        probes = {"fault": ("fault check", "second.sh", "before", "after")}
        checks = dict(WAYS=dict(direct=direct, indirect=indirect, unrelated=unrelated),
                      SOURCE_PROBES=set(), load=lambda *_: SimpleNamespace(FAULTS=probes))
        with patch.object(stack, "ROOT", self.repo):
            self.assertEqual(stack.command_scenarios(checks, "target.sh"),
                             {"direct", "indirect", "fault check"})
            import integration_gate as gate
            digest = stack.launch_inventory(self.repo, "target.sh", ["direct"], vars(gate))
            for line in ('bash "$name.sh"', 'source "$LIB_DIR/$cmd"', 'if "$LIB_DIR/$cmd"',
                         'bash "$LIB_DIR/$cmd"', 'python3 "$LIB_DIR/$cmd"', 'bash "$name".sh',
                         '. "$LIB_DIR/$cmd"', 'exec "${name:-x}.sh"'):
                with self.subTest(line=line):
                    (lib / "second.sh").write_text(line)
                    self.assertNotEqual(digest, stack.launch_inventory(
                        self.repo, "target.sh", ["direct"], vars(gate)))

    def test_root_launcher_survives_reader_refresh_as_a_boundary(self):
        self.assert_scoped_steps_separate(dispatch=("create-issue",
            "import subprocess, sys\nsubprocess.run([sys.argv[1]])\n"))

    def test_hidden_and_nested_launch_inputs(self):
        import stack
        import integration_gate as gate
        self.integration_heads(2)
        def digest():
            return stack.launch_inventory(self.repo, "templates/review/lib/batch.sh",
                                          ["stops: joint failures"], vars(gate))
        before = digest()
        for name in (".claude/hooks/new", "other/subdir/settings.json", "launcher"):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text("first")
            added = digest()
            self.assertNotEqual(before, added)
            path.write_text("second")
            self.assertNotEqual(added, digest())
            path.unlink()
            self.assertEqual(before, digest())
        link = self.repo / ".claude/skills/example"
        link.parent.mkdir(parents=True, exist_ok=True)
        (self.repo / ".agents/skills/example").mkdir(parents=True)
        link.symlink_to("../../.agents/skills/example")
        self.assertNotEqual(before, digest())
        link.unlink()
        link.symlink_to("../../tools")
        with self.assertRaisesRegex(ValueError, "unverified launch source"):
            digest()

    def test_new_python_dispatcher_requires_a_launch_review(self):
        self.assert_scoped_steps_separate(dispatch=("templates/review/lib/new.py",
            "import subprocess, sys\nsubprocess.run([sys.argv[1]])\n"))

    def test_shell_alias_survives_reader_refresh_as_a_boundary(self):
        self.assert_scoped_steps_separate(dispatch=("templates/review/lib/publish.sh",
            '\nhere=$(dirname "$0")\nbash "$here/$cmd"\n'))

    def test_launch_review_tracks_coverage_and_source_membership(self):
        import stack
        import integration_gate as gate
        self.scoped_workflows()
        def digest(ways):
            return stack.launch_inventory(self.repo, "templates/review/lib/batch.sh", ways, vars(gate))
        ways = ["stops: joint failures"]
        before = digest(ways)
        self.assertNotEqual(before, digest(["the base moves"]))
        (self.repo / "tools/test_local.py").write_text("assert True")
        self.assertEqual(before, digest(ways))
        (self.repo / "templates/review/lib/common.sh").unlink()
        self.assertNotEqual(before, digest(ways))

    def test_no_known_call_cannot_authorize_sharing(self):
        import stack
        def dynamic(world):
            world.step(world.selected)
        checks = dict(WAYS={"unknown": dynamic}, SOURCE_PROBES=set())
        self.assertFalse(stack.command_scenarios(checks, "unknown.sh"))

    def test_dynamic_step_alongside_known_step_stays_separate(self):
        import stack
        def direct(world):
            world.step("batch.sh")
        def helper(world):
            world.step(world.selected)
        def other(world):
            helper(world)
        checks = dict(WAYS={"direct": direct, "unknown": other}, SOURCE_PROBES=set())
        self.assertFalse(stack.command_scenarios(checks, "batch.sh"))

    def test_scoped_workflow_catches_a_failure_before_the_tip(self):
        import stack
        from unittest.mock import patch
        heads = self.scoped_workflows(broken=True)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaisesRegex(SystemExit, "broken routing"):
                stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*2)

    def assert_scoped_steps_separate(self, **kwargs):
        import stack
        from unittest.mock import patch
        heads = self.scoped_workflows(**kwargs)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            plan = stack.integration_ranges(self.git("rev-parse", "HEAD"), heads, [self.result]*2)
        self.assertEqual(plan, [range(1), range(1, 2)])

    def test_changed_scope_cannot_authorize_itself(self):
        self.assert_scoped_steps_separate(change_scope=True)

    def test_stale_scope_keeps_both_checks(self):
        self.assert_scoped_steps_separate(stale=True)

    def test_repeated_workflow_keeps_both_checks(self):
        self.assert_scoped_steps_separate(repeat=True)

    def assert_fixture_suffix(self, *, stale=False, policy=False, repeated=False,
                              script='templates/review/lib/publish.sh', dynamic=False,
                              companion=None, through_merge=False, change=None):
        import integration_gate as gate
        import stack
        from unittest.mock import patch
        probe = self.repo / "tools/test_hidden_target.py"
        if dynamic:
            probe.write_text(
                "from pathlib import Path\nimport unittest\nclass Check(unittest.TestCase):\n"
                "    def test_command(self):\n"
                "        script = next(Path('../templates/review/lib').glob('pub*sh'))\n"
                "        self.assertNotIn('# response handling', script.read_text())\n")
        if companion:
            companion_path = self.repo / "tools/test_response.py"
            if companion != "added":
                companion_path.write_text("import unittest\n")
        sample = self.repo / "tools/fixtures/responses/checks.json"
        if change in ("response", "rename", "removed", "mode", "invalid"):
            sample.parent.mkdir(parents=True)
            sample.write_text('{"checks": []}')
        independent = self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "fixture-change")
        manifest = self.repo / "tools/project-inputs.json"
        spec = json.loads(manifest.read_text())
        if change == "standin":
            new_command = self.repo / "tools/stand-ins/provider"
            new_command.write_text("#!/bin/sh\nexit 0\n")
            new_command.chmod(0o755)
        elif change == "rename":
            sample.rename(sample.with_name("pending.json"))
        elif change == "removed":
            sample.unlink()
        elif change == "mode":
            sample.chmod(0o755)
            sample.write_text('{"other": true}')
        elif change == "invalid":
            sample.write_text("{")
        elif change == "response":
            sample.write_text('{"checks": ["pending"]}')
        for name in (() if change else (script, "tools/stand-ins/gh")):
            with (self.repo / name).open("a") as out:
                out.write("# response handling\n")
        if companion:
            if companion == "removed":
                companion_path.unlink()
            else:
                companion_path.write_text(
                    "import unittest\nclass Response(unittest.TestCase):\n"
                    f"    def test_response(self): self.assertTrue({companion != 'broken'})\n")
        for group in ("shell_readers", "fixed_paths"):
            if script in spec[group]:
                spec[group][script] = hashlib.sha256((self.repo / script).read_bytes()).hexdigest()
        if policy:
            spec["non_inputs"]["new.py"] = {"untrusted": "not reviewed"}
        if not stale:
            commands = gate.command_inputs(self.repo, reviewed=spec["fixed_paths"])
            signature = gate.scenario_signature(self.repo, commands, reviewed=spec["fixed_paths"])
            self.assertTrue(signature)
            spec.update(readers=signature, independent_data=signature)
        manifest.write_text(json.dumps(spec))
        self.commit("change the command and its test double")
        heads = [self.git("rev-parse", "HEAD")]
        for i, step in enumerate(independent):
            if dynamic and not i:
                probe.write_text("# removed assertion\n")
                self.commit("mask a transient failure")
            elif repeated and i:
                with (self.repo / "tools/test_item0.py").open("a") as out:
                    out.write("# same reader again\n")
                self.commit("edit the same module again")
            else:
                self.git("cherry-pick", step)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        if through_merge:
            self.land_chain(True, heads)
            rows = self.log.read_text().splitlines()
            self.assertEqual(rows.count("closed"), 3)
            self.assertEqual(rows.count("gate"), 2)
            return
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            plan = stack.integration_ranges(base, heads, [self.result]*3)
        separate = stale or policy or repeated or companion == "removed" or change in ("mode", "invalid")
        expected = [range(i, i+1) for i in range(3)] if separate else [range(1), range(1, 3)]
        self.assertEqual(plan, expected)

    def test_new_standin_with_test_through_merge(self):
        self.assert_fixture_suffix(change="standin", companion="added", through_merge=True)

    def test_recorded_response_through_merge(self):
        self.assert_fixture_suffix(change="response", through_merge=True)

    def test_renamed_response_replans_suffix(self):
        self.assert_fixture_suffix(change="rename")

    def test_deleted_response_replans_suffix(self):
        self.assert_fixture_suffix(change="removed")

    def test_edited_response_rejects_mode_change(self):
        self.assert_fixture_suffix(change="mode")

    def test_malformed_response_keeps_boundaries(self):
        self.assert_fixture_suffix(change="invalid")

    def test_stale_response_inventory_keeps_boundaries(self):
        self.assert_fixture_suffix(change="response", stale=True)

    def test_fixture_with_own_test_through_merge(self):
        self.assert_fixture_suffix(companion="edited", through_merge=True)

    def test_fixture_with_new_local_test(self):
        self.assert_fixture_suffix(companion="added")

    def test_removed_test_after_fixture_keeps_boundaries(self):
        self.assert_fixture_suffix(companion="removed")

    def test_fixture_with_broken_local_test(self):
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            self.assert_fixture_suffix(companion="broken")
        self.assertIn("test_response", failure.exception.cmd)

    def test_replan_preserves_earlier_dynamic_test(self):
        with self.assertRaises(subprocess.CalledProcessError) as failure:
            self.assert_fixture_suffix(dynamic=True)
        self.assertIn("test_hidden_target", failure.exception.cmd)

    def test_replan_after_pinned_shell(self):
        self.assert_fixture_suffix(script="templates/review/lib/device.sh")

    def test_replan_after_pinned_python(self):
        self.assert_fixture_suffix(script="templates/review/lib/triage.py")

    def test_reviewed_fixture_keeps_local_suffix(self):
        self.assert_fixture_suffix()

    def test_stale_fixture_keeps_boundaries(self):
        self.assert_fixture_suffix(stale=True)

    def test_changed_fixture_policy_keeps_boundaries(self):
        self.assert_fixture_suffix(policy=True)

    def test_repeated_module_after_fixture_keeps_boundaries(self):
        self.assert_fixture_suffix(repeated=True)

    def test_inventory_refresh_keeps_independent_suffix(self):
        import integration_gate as gate
        import json
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        manifest = self.repo / "tools/project-inputs.json"

        def record():
            signature = gate.scenario_signature(self.repo, gate.command_inputs(self.repo))
            self.assertTrue(signature)
            spec = json.loads(manifest.read_text())
            spec.update(readers=signature, independent_data=signature)
            manifest.write_text(json.dumps(spec))
            self.commit("audit")
            return self.git("rev-parse", "HEAD")

        base = self.git("rev-parse", "HEAD")
        with (self.repo / "update.sh").open("a") as out:
            out.write("\necho updated\n")
        heads = [record()]
        for i in range(2):
            (self.repo / f"tools/test_new{i}.py").write_text(
                "import unittest\nclass Case(unittest.TestCase):\n    def test_ok(self): pass\n")
            self.commit(f"new {i}")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*3),
                             [range(1), range(1, 3)])

    def test_audited_transition_rule_checks_every_report_before_sharing(self):
        self.assert_transition_boundary(False)

    def test_runner_rule_change_preserves_independent_suffix_and_checks_middle_step(self):
        self.assert_transition_boundary(True)

    def insert_rule(self, source, name, extra):
        import ast
        matches = [node for node in ast.parse(source).body
                   if isinstance(node, ast.FunctionDef) and node.name == name]
        self.assertEqual(len(matches), 1, f"Expected one top-level function {name}")
        function = matches[0]
        first = function.body[0]
        line = first.end_lineno if ast.get_docstring(function) is not None else first.lineno - 1
        lines = source.splitlines(keepends=True)
        lines.insert(line, extra + "\n")
        changed = "".join(lines)
        compile(changed, name, "exec")
        return changed

    def test_insert_rule_targets_one_function(self):
        for doc in ("", '    """New wording."""\n'):
            source = "def check(x):\n" + doc + "    return x\n"
            changed = self.insert_rule(source, "check", "    x += 1")
            self.assertEqual(changed, source.replace("    return", "    x += 1\n    return"))
        for invalid in ("", source * 2):
            with self.assertRaisesRegex(AssertionError, "one top-level function check"):
                self.insert_rule(invalid, "check", "    x += 1")

    def assert_transition_boundary(self, runner):
        import integration_gate as gate
        import stack
        from unittest.mock import patch
        independent = self.integration_heads(6)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "reports")
        driver = self.repo / "tools/integration_gate.py"
        name = "verify_runner" if runner else "check_transition"
        extra = '    if result == "missing": diagnostics.append("missing evidence")'
        if runner:
            extra = ('    if os.getenv("CHECK_MIDDLE") == Path(candidate).name:\n'
                     '        raise ValueError("missing evidence")')
        driver.write_text(self.insert_rule(driver.read_text(), name, extra))
        manifest = self.repo / "tools/project-inputs.json"
        spec = json.loads(manifest.read_text())
        spec["fixed_paths"]["tools/integration_gate.py"] = hashlib.sha256(driver.read_bytes()).hexdigest()
        commands = gate.command_inputs(self.repo, reviewed=spec["fixed_paths"])
        signature = gate.scenario_signature(self.repo, commands)
        spec.update(readers=signature, independent_data=signature)
        manifest.write_text(json.dumps(spec))
        self.commit("check each report")
        heads = [self.git("rev-parse", "HEAD")]
        for step in independent:
            self.git("cherry-pick", step)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        missing = self.result.with_name("missing")
        missing.write_text("missing")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            reports = [self.result] * len(heads)
            self.assertEqual(stack.integration_ranges(base, heads, reports),
                             [range(1), range(1, 7)])
            if runner:
                os.environ["CHECK_MIDDLE"] = "0"
            reports[1] = missing
            with self.assertRaisesRegex(SystemExit, "missing evidence"):
                stack.integration_ranges(base, heads[:3], reports[:3])

    def test_checker_change_cannot_hide_a_later_repaired_module(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        heads = []
        for name, source in [("integration_gate.py", "changed = True"),
                             ("test_item0.py", "raise AssertionError('first version')"),
                             ("test_item0.py", "import unittest")]:
            path = self.repo / "tools" / name
            if name == "integration_gate.py":
                source = path.read_text() + "\n" + source
            path.write_text(source + "\n")
            self.commit(source.splitlines()[-1])
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(base, heads, [self.result]*3)
            self.assertIn("test_item0", failure.exception.cmd)

    def test_independent_command_edits_share_faults_but_keep_local_checks(self):
        import stack
        import runpy
        from unittest.mock import Mock
        checks = runpy.run_path(str(Path(__file__).with_name("whole-way.py")))
        checks["SHELL_PROBES"] = ()
        checks["try_way"] = Mock(return_value=[])
        checks["prove"] = Mock(return_value=[])
        old, middle, tip = [self.repo / label for label in ("old", "middle", "tip")]
        for root in (old, middle, tip):
            root.mkdir()
            (root / "AGENTS.md").write_text("See `publish.sh --check`." if root != old else "See help.")
            (root / "README.md").write_text("See `number.sh task`." if root == tip else "See help.")
        stack.check_references(old, middle, checks, Path(__file__).resolve().parents[1], True, tip)
        checks["try_way"].assert_called()
        checks["prove"].assert_not_called()
        (tip / "AGENTS.md").write_text("See help.")
        stack.check_references(old, middle, checks, Path(__file__).resolve().parents[1], True, tip)
        self.assertEqual({fault[1] for fault in checks["prove"].call_args.args[1].values()}, {"publish.sh"})

    def test_noop_shell_checks_do_not_read_each_other(self):
        import stack
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tools").mkdir()
            first = root / "tools/test-first.sh"
            other = root / "tools/test-second.sh"
            first.write_text("#!/bin/sh\ntrue\n")
            other.write_text("#!/bin/bash\nset -e\ntrue\n")
            self.assertFalse(set(stack.command_checks(root, first)))
            for program in (b"#!/bin/bash\ncat foo\n", b"true\ncat foo\n", b"# comment\nstat foo"):
                self.assertTrue(stack.shell_reads_inputs(program))
            other.write_text("test -s \"$input\"\n")
            self.assertIn("tools/test-second.sh", set(stack.command_checks(root, first)))

    def test_indirect_file_comparisons_are_readers(self):
        import stack
        for source in (b"from pathlib import Path; Path(name).is_file()",
                       b"import os; os.path.getsize(name)",
                       b"from os.path import getmtime as stamp; stamp(name)",
                       b"from filecmp import cmp as same; same(a, b)",
                       b"import filecmp as f; f.cmp(left, right)",
                       b"from pathlib import Path; Path(name).with_suffix(ext).stat()"):
            with self.subTest(source=source):
                self.assertTrue(stack.computed_import(source))

    def test_changed_checker_separates_gates(self):
        self.land_chain(True, self.integration_heads(3, checker=1))
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 3)

    def test_exact_checker_restore_resumes_sharing_only_after_both_boundaries(self):
        import stack
        from unittest.mock import patch
        independent = self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "restored")
        checker = self.repo / "tools/whole-way.py"
        original = checker.read_bytes()
        heads = []
        for data in (original + b"\nREVISED = True\n", original):
            checker.write_bytes(data)
            self.commit("checker boundary")
            heads.append(self.git("rev-parse", "HEAD"))
        for step in independent:
            self.git("cherry-pick", step)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result] * len(heads)),
                             [range(1), range(1, 2), range(2, 4)])

    def test_collision_preserves_both_shared_parts(self):
        self.land_chain(True, self.integration_heads(4, repeat=2))
        self.assert_jobs(2)
        self.assertEqual([row for row in self.log.read_text().splitlines() if row.startswith("report ")],
                         ["report task 2", "report task 4"])
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 2)

    def test_new_checker_owns_intermediate_reports_after_boundary(self):
        self.assert_boundary("integration_gate.py")

    def test_changed_stack_driver_cannot_hide_intermediate_failures(self):
        self.assert_boundary("stack.py")

    def assert_boundary(self, name):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        path = self.repo / "tools" / name
        with path.open("a") as out:
            out.write("""
def check_transition(parent, child, report, problems, *args):
    if report != "covered":
        problems.append("missing new evidence")
""")
        self.commit("change report rules")
        heads = [self.git("rev-parse", "HEAD")]
        for i in range(2):
            with (self.repo / f"tools/test_item{i}.py").open("a") as out:
                out.write("class Changed(unittest.TestCase):\n    def test_change(self): pass\n")
            self.commit(str(i))
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        good = self.result.with_name("covered")
        good.write_text("covered")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [good, self.result, good]),
                             [range(1), range(1, 2), range(2, 3)])

    def refresh_fixture_readers(self, readers):
        manifest = self.repo / "tools/project-inputs.json"
        inventory = json.loads(manifest.read_text())
        inventory.update(readers=readers, independent_data=readers)
        manifest.write_text(json.dumps(inventory))

    def test_module_coupling_and_local_fixture_reads(self):
        import stack
        import integration_gate
        from unittest.mock import patch
        self.integration_heads(2)
        tools = self.repo / "tools"
        for index in range(2):
            (tools / f"case{index}.txt").write_text("ok")
        def plan(audit):
            branch = "local" if audit else "unknown"
            if audit:
                commands = integration_gate.command_inputs(self.repo)
                key = integration_gate.scenario_signature(self.repo, commands)
                self.refresh_fixture_readers(key)
            else:
                reader = tools / "whole-way.py"
                reader.write_text(reader.read_text() + "\nfrom pathlib import Path\n"
                                  "if __name__ == '__main__':\n"
                                  "    assert Path('tools/test_item0.py').read_bytes() != "
                                  "Path('tools/test_item1.py').read_bytes()\n")
            self.commit(branch)
            base = self.git("rev-parse", "HEAD")
            self.git("checkout", "-qb", branch)
            heads = []
            for index in range(2):
                (tools / f"test_item{index}.py").write_text(
                    "import unittest\nfrom pathlib import Path\n"
                    "class Local(unittest.TestCase):\n"
                    f"    def test_data(self): self.assertEqual(Path('case{index}.txt').read_text(), 'ok')\n")
                self.commit(str(index))
                heads.append(self.git("rev-parse", "HEAD"))
            self.git("checkout", "-q", "main")
            with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
                return stack.integration_ranges(base, heads, [self.result]*2)
        outcomes = plan(True), plan(False)
        self.assertEqual(outcomes, ([range(2)], [range(1), range(1, 2)]))

    def test_verified_checker_may_still_compare_different_paths(self):
        import stack
        import integration_gate
        from unittest.mock import patch
        docs = ("guides/first.md", "notes/second.md")
        self.integration_heads(2, documents=docs)
        reader = self.repo / "tools/whole-way.py"
        reader.write_text(reader.read_text().replace(
            '    failures = gate(sys.argv[2], report)',
            '    project = Path(sys.argv[2])\n'
            '    assert (project / "guides/first.md").read_text() == (project / "notes/second.md").read_text()\n'
            '    failures = gate(sys.argv[2], report)'))
        manifest = self.repo / "tools/project-inputs.json"
        spec = json.loads(manifest.read_text())
        spec["readers"] = integration_gate.scenario_signature(self.repo, integration_gate.command_inputs(self.repo))
        manifest.write_text(json.dumps(spec))
        self.commit("audit the new comparison")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "coupled")
        heads = []
        for doc in docs:
            (self.repo / doc).write_text("# Revised guide\n")
            self.commit(doc)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.assertIsNotNone(integration_gate.audited_commands(self.repo))
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*2),
                             [range(1), range(1, 2)])

    def test_sample_data_can_share_but_configuration_and_broken_samples_cannot(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "samples")
        heads = []
        for name, value in (("examples/one.json", '{"demo":1}'), ("cases/two.json", '[2]'),
                            ("settings.json", '{}'), ("examples/three.json", '{')):
            path = self.repo / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value)
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*4),
                             [range(2), range(2, 3), range(3, 4)])

    def test_independent_plain_data_files_share_the_tip(self):
        self.check_guides(("cases/alpha.txt", "examples/beta.csv"), False)

    def test_existing_rule_catches_mismatch_before_later_change_hides_it(self):
        docs = ("README.md", "requirements/intent.md")
        self.integration_heads(2, documents=docs)
        self.git("checkout", "-qb", "new-rule")
        reader = self.repo / "tools/whole-way.py"
        reader.write_text(reader.read_text().replace(
            '    failures = gate(sys.argv[2], report)',
            '    candidate_root = Path(sys.argv[2])\n'
            '    if (candidate_root / "README.md").read_bytes() != '
            '(candidate_root / "requirements/intent.md").read_bytes():\n'
            '        raise SystemExit("documents disagree")\n'
            '    failures = gate(sys.argv[2], report)'))
        self.commit("check that the two documents match")
        self.git("checkout", "-q", "main")
        self.git("merge", "--ff-only", "new-rule")
        self.git("checkout", "-q", "new-rule")
        heads = []
        for doc in docs:
            (self.repo / doc).write_text("# Revised guide\n")
            self.commit(doc)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.land_chain(True, heads, rejected=True, error="documents disagree",
                        completed_reports=["report task 1"])

    def test_gate_imports_test_named_helpers_before_later_repair(self):
        self.check_helper_import("import test_left as left, test_right as right")

    def test_computed_import_does_not_hide_intermediate_failure(self):
        self.check_helper_import('from importlib import import_module as load; '
                                 'left, right = (load(f"test_{side}") for side in ("left", "right"))')

    def test_computed_script_does_not_hide_intermediate_failure(self):
        self.check_helper_import('from types import SimpleNamespace; '
                                 'left, right = (SimpleNamespace(**runpy.run_path(str(Path(sys.argv[2]) / '
                                 '"tools" / f"test_{side}.py"))) for side in ("left", "right"))')

    def check_helper_import(self, statement):
        import integration_gate
        self.integration_heads(2)
        tools = self.repo / "tools"
        reader = tools / "whole-way.py"
        reader.write_text(reader.read_text().replace(
            '    failures = gate(sys.argv[2], report)',
            '    sys.path.insert(0, str(Path(sys.argv[2]) / "tools"))\n'
            f'    {statement}\n'
            '    if left.answer != right.answer: raise SystemExit("helpers disagree")\n'
            '    failures = gate(sys.argv[2], report)'))
        local = "import unittest\nclass Local(unittest.TestCase):\n    def test_value(self): self.assertGreater(answer, 0)\n"
        helpers = [tools / name for name in ("test_left.py", "test_right.py")]
        for helper in helpers:
            helper.write_text(local + "answer = 1\n")
        commands = integration_gate.command_inputs(self.repo)
        readers = integration_gate.scenario_signature(self.repo, commands)
        (tools / "project-inputs.json").write_text(json.dumps(dict(readers=readers)))
        self.commit("checker imports helpers")
        self.git("checkout", "-qB", "main", "HEAD")
        self.git("checkout", "-qb", "helpers")
        heads = []
        for helper in helpers:
            helper.write_text(local + "answer = 2\n")
            self.commit(helper.name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.land_chain(True, heads, rejected=True, error="helpers disagree",
                        completed_reports=["report task 1"])

    def test_new_rule_catches_mismatch_before_later_change_hides_it(self):
        docs = ("README.md", "requirements/intent.md")
        self.integration_heads(2, documents=docs)
        self.git("checkout", "-qb", "new-rule")
        reader = self.repo / "tools/whole-way.py"
        reader.write_text(reader.read_text().replace(
            '    failures = gate(sys.argv[2], report)',
            '    candidate_root = Path(sys.argv[2])\n'
            '    if (candidate_root / "README.md").read_bytes() != '
            '(candidate_root / "requirements/intent.md").read_bytes():\n'
            '        raise SystemExit("documents disagree")\n'
            '    failures = gate(sys.argv[2], report)'))
        self.commit("check that the two documents match")
        heads = [self.git("rev-parse", "HEAD")]
        for doc in docs:
            (self.repo / doc).write_text("# Revised guide\n")
            self.commit(doc)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.land_chain(True, heads, rejected=True, error="documents disagree",
                        completed_reports=["report task 1", "report task 2"])

    def test_new_modules_share_but_project_prompts_and_scripts_collide(self):
        import stack
        from unittest.mock import patch
        prompt = "templates/review/lib/prompts/demo.md"
        self.integration_heads(2, documents=[prompt])
        import integration_gate
        fixture = self.repo / "tools/test_literal_fixture.py"
        fixture.write_text('names = ("test_new_a.py", "test_new_b.py")\n')
        commands = integration_gate.command_inputs(self.repo)
        readers = integration_gate.scenario_signature(self.repo, commands)
        self.refresh_fixture_readers(readers)
        self.commit("literal fixture")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "add-tests")
        heads = []
        for name in ("tools/test_new_a.py", "tools/test_new_b.py", prompt,
                     "templates/review/lib/common.sh"):
            with (self.repo / name).open("a") as out:
                if name.endswith(".py"):
                    out.write("import unittest\nclass New(unittest.TestCase):\n"
                              "    def test_example(self): self.assertTrue(True)\n")
                else:
                    out.write("# additional exercise\n")
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with (patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env),
              patch.object(stack, "check_references") as references):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*4),
                             [range(3), range(3, 4)])
            # The prompt is the last change in its group. The tip covers it.
            references.assert_not_called()

    def test_compatible_suffix_after_a_tool_changes(self):
        self.integration_heads(6)
        self.git("checkout", "-qb", "publish-change")
        (self.repo / "tools/example-publisher.sh").write_text("echo publish\n")
        self.commit("change publishing")
        heads = [self.git("rev-parse", "HEAD")]
        for i in range(6):
            with (self.repo / f"tools/test_item{i}.py").open("a") as out:
                out.write("class Case(unittest.TestCase):\n    def test_step(self): pass\n")
            self.commit(str(i))
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.land_chain(True, heads)
        events = self.log.read_text().splitlines()
        self.assertEqual(events.count("gate"), 2)
        self.assertEqual([row for row in events if row.startswith("report ")],
                         ["report task 1", "report task 7"])

    def test_added_driver_inputs_cannot_authorize_their_own_batches(self):
        import stack
        with tempfile.TemporaryDirectory() as folder:
            parent, child = (Path(folder) / name for name in ("before", "after"))
            for root in (parent, child):
                (root / "tools").mkdir(parents=True)
            helper = parent / "tools/driver.py"
            helper.write_text("import sys, extra as helper\n")
            for name in ("extra", "sys", "sitecustomize", "free"):
                key = "tools/" + name + ".py"
                (child / key).write_text("print(1)\n")
                def readers(root):
                    return {"existing"} if root == parent else {"existing", key}
                self.assertEqual(stack.standalone_addition({key}, parent, child, readers), name == "free")
                self.assertFalse(stack.standalone_addition({key}, parent, child, lambda root: set()))
                self.assertFalse(stack.standalone_addition({key, "tools/driver.py"}, parent, child, readers))

    def test_local_python_utility_does_not_split_later_independent_tests(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        tools = self.repo / "tools"
        (tools / "example_publisher.py").write_text("print('published')\n")
        self.commit("standalone publisher")
        heads = [self.git("rev-parse", "HEAD")]
        for number in range(2):
            with (tools / f"test_item{number}.py").open("a") as out:
                out.write("class Added(unittest.TestCase):\n    def test_more(self): pass\n")
            self.commit("one more assertion")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*3),
                             [range(3)])

    def test_revised_scenario_driver_replans_eight_independent_units(self):
        self.assert_driver_suffix(8, False)

    def test_revised_scenario_reading_a_unit_keeps_that_step_separate(self):
        self.assert_driver_suffix(3, True)

    def test_reviewed_runner_changes_replan_independent_modules(self):
        self.assert_driver_suffix(3, False, ("stack.py", "faults.py"))

    def test_reviewed_runner_reading_a_unit_keeps_that_step_separate(self):
        self.assert_driver_suffix(3, True, ("faults.py",))

    def test_refreshed_runner_keeps_guides_and_units_together(self):
        self.assert_driver_suffix(4, False, ("stack.py",), guides=("docs/a.md", "docs/b.md"))

    def test_scheduling_changes_preserve_independent_guides(self):
        self.assert_driver_suffix(2, False, ("whole-way.py",), guides=("docs/a.md", "docs/b.md"))

    def test_timeout_changes_preserve_independent_guides(self):
        self.assert_driver_suffix(2, False, ("integration_gate.py",), guides=("docs/a.md", "docs/b.md"))

    def test_added_fault_keeps_independent_guides_together(self):
        self.assert_driver_suffix(3, False, ("faults.py",), guides=("a.md", "b.md", "c.md"))

    def test_worker_helper_cannot_join_dependent_guides(self):
        self.assert_driver_suffix(2, True, ("check_workers.py",), guides=("a.md", "b.md"))

    def test_new_reader_cannot_join_guides(self):
        self.assert_driver_suffix(2, True, ("faults.py",), guides=("a.md", "b.md"))

    def assert_driver_suffix(self, count, reads_unit, runners=("whole-way.py",), guides=()):
        import integration_gate as gate
        import stack
        from unittest.mock import patch
        independent = self.integration_heads(count, documents=guides)
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "capacity")
        manifest = self.repo / "tools/project-inputs.json"
        spec = json.loads(manifest.read_text())
        fixed = spec["fixed_paths"]
        for name in runners:
            driver = self.repo / "tools" / name
            script = driver.read_text().replace("capacity=lambda: 3", "capacity=lambda: 2")
            if guides and name == "stack.py":
                script = script.replace("timeout=180)", "timeout=175)")
            elif guides and name == "check_workers.py":
                script += "\nfrom pathlib import Path\nassert Path('a.md').read_text() == Path('b.md').read_text()\n"
            elif guides and name == "integration_gate.py":
                script = script.replace("timeout=600,", "timeout=550,")
            elif guides and name == "faults.py":
                script = script.replace("FAULTS = {", "FAULTS = {\n    'extra': ('check', 'common.sh', 'old', 'new'),")
                if reads_unit:
                    script += "\nassert Path('a.md').read_text() == Path('b.md').read_text()\n"
            elif name != "whole-way.py":
                script += '\nimport sys; print("completed", file=sys.stderr)\n'
            if reads_unit and not guides:
                script += '\nif __name__ == "__main__":\n    assert Path(sys.argv[2], "tools/test_item0.py").read_text()\n'
            driver.write_text(script)
            fixed["tools/" + name] = hashlib.sha256(driver.read_bytes()).hexdigest()
        commands = gate.command_inputs(self.repo, reviewed=fixed)
        signature = gate.scenario_signature(self.repo, commands, reviewed=fixed)
        spec.update(readers=signature, independent_data=signature)
        manifest.write_text(json.dumps(spec))
        self.commit("change worker capacity")
        heads = [self.git("rev-parse", "HEAD")]
        for step in independent:
            self.git("cherry-pick", step)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            plan = stack.integration_ranges(base, heads, [self.result] * len(heads))
        if reads_unit:
            self.assertEqual(plan[:2], [range(1), range(1, 2)])
        else:
            self.assertEqual(plan, [range(1), range(1, count + 1)])

    def test_comment_only_checker_keeps_independent_suffix(self):
        import stack
        from unittest.mock import patch
        heads = self.integration_heads(3, checker=0)
        base = self.git("rev-parse", "HEAD")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*3), [range(1), range(1, 3)])

    def test_shell_guard_runs_locally_without_splitting_independent_modules(self):
        self.shared_suffix(False)

    def test_independent_documents_share_after_standalone_workflow(self):
        self.shared_suffix(True)

    def test_shell_guard_on_documents_runs_without_splitting(self):
        self.shared_suffix(False, guides=True)

    def test_shared_python_document_reader_checks_each_transition(self):
        self.shared_suffix(False, guides=True, reader=True)

    def test_self_path_check_does_not_split_documents(self):
        import stack
        for line in ('Path("README.md").is_file()', 'Path(__file__).parent.joinpath("README.md").is_file()',
                     '__file__ = "README.md"; Path(__file__).is_file()'):
            self.assertTrue(stack.computed_import("from pathlib import Path\n" + line))
        self.shared_suffix(False, guides=True, self_path=True)

    def shared_suffix(self, workflow, full=False, guides=False, self_path=False, reader=False, dynamic=False):
        import stack
        from unittest.mock import patch
        self.integration_heads(2, documents=["README.md", "AGENTS.md"])
        tools = self.repo / "tools"
        if not workflow:
            (tools / "test-health.sh").write_text("set -eu\npython3 -c 'assert 1'\n")
            if reader:
                (tools / "test_docs.py").write_text(
                    "import unittest\nfrom pathlib import Path\nclass Docs(unittest.TestCase):\n"
                    "    def test_docs(self):\n"
                    "        for name in ('README.md', 'AGENTS.md'):\n"
                    "            self.assertTrue((Path(__file__).parents[1] / name).is_file())\n")
            if dynamic:
                (self.repo / "configuration.txt").write_text("ok")
                (tools / "test_config.py").write_text(
                    "import unittest\nfrom pathlib import Path\nclass Config(unittest.TestCase):\n"
                    "    def test_config(self):\n"
                    "        self.assertEqual(Path('../configuration' + '.txt').read_text(), 'ok')\n")
            if self_path:
                (tools / "test_identity.py").write_text(
                    "from pathlib import Path\nimport unittest\nclass Location(unittest.TestCase):\n"
                    "    def test_self(self):\n        self.assertTrue(Path(__file__).is_file())\n")
            self.commit("local guard")
        base = self.git("rev-parse", "HEAD")
        heads = []
        if workflow:
            (self.repo / "templates/review/lib/standalone.sh").write_text("echo ready\n")
            self.commit("new library command")
            heads.append(self.git("rev-parse", "HEAD"))
        for index, name in enumerate(("README.md", "AGENTS.md")):
            path = self.repo / name if workflow or guides else tools / f"test_item{index}.py"
            with path.open("a") as out:
                out.write("# Clarification.\n")
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        expected = [range(1), range(1, 3)] if workflow else [range(2)]
        if full:
            import runpy
            self.git("branch", "stack-test", heads[-1])
            self.git("checkout", "-qB", "main", "HEAD")
            self.land_chain(True, heads)
            lines = self.log.read_text().splitlines()
            reports = [i for i, line in enumerate(lines) if line.startswith("report ")]
            self.assertEqual([lines[i] for i in reports],
                             [f"report task {batch.stop}" for batch in expected])
            checks = runpy.run_path(self.env["REAL_CHECK"])
            faults = runpy.run_path(str(Path(__file__).with_name("faults.py")))["FAULTS"]
            for i, start in enumerate(reports):
                end = reports[i+1] if i+1 < len(reports) else len(lines)
                part = lines[start:end]
                self.assertEqual(part.count("gate"), 1)
                self.assertCountEqual([row[9:] for row in part if row.startswith("scenario ")],
                                      ["files", *checks["WAYS"]])
                # The edited library and the revised guides each compare
                # their own fault classes with the base. The other class
                # has unchanged inputs and runs on the candidate alone.
                extra = [name for name, fault in faults.items() if (workflow or guides)
                         and (fault[0] in checks["TEXT_PROBES"]) == (guides or i == 1)]
                self.assertCountEqual([row[9:] for row in part if row.startswith("mutation ")],
                                      [*faults, *extra])
                print("Verified report", expected[i].stop, "scenarios", 1 + len(checks["WAYS"]),
                      "faults", len(faults) + len(extra), flush=True)
            return
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with patch.object(stack, "check_modules", wraps=stack.check_modules) as local:
                batches = stack.integration_ranges(base, heads, [self.result]*len(heads))
                if not workflow:
                    self.assertEqual(sum("tools/test-health.sh" in call.args[1]
                                         for call in local.call_args_list), 2)
                if dynamic:
                    self.assertEqual(sum("tools/test_config.py" in call.args[1]
                                         for call in local.call_args_list), 2)
                if reader:
                    self.assertEqual(sum("tools/test_docs.py" in call.args[1]
                                         for call in local.call_args_list), 2)
                self.assertEqual(batches, expected)

    def test_shell_command_dependencies_are_seen_in_either_order(self):
        import stack
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tools").mkdir()
            provider, consumer = "tools/provider.sh", "tools/consumer.sh"
            (root / provider).write_text("echo ready")
            for body, related in (('name=provider\nbash tools/$name.sh', True),
                                  ('n=provider\n. "tools/${n}.sh"', True),
                                  ('n=provider\n"tools/$n.sh"', True),
                                  ('bash tools/pro[v]ider.sh', True),
                                  ('n=provider\n/bin/bash tools/$n.sh', True),
                                  ('n=provider\npython3 tools/$n.py', True),
                                  ('tools/pro{vi,xy}der.sh', True),
                                  ('echo ready', False)):
                with self.subTest(body=body):
                    (root / consumer).write_text(body)
                    readers = set()
                    list(stack.command_checks(root, root / provider, readers))
                    self.assertEqual(consumer in readers, related)
                    found = stack.prior_inputs(root, {consumer}, {provider, consumer}, {provider})
                    self.assertEqual(provider in found, related)

    def test_shell_modules_and_printed_arguments(self):
        import stack
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tools").mkdir()
            provider, consumer = "tools/provider.py", "tools/consumer.sh"
            (root / provider).write_text("print(1)")
            for body, related in (("python3 -m tools.provider", True),
                                  ("cd tools\npython3 -m provider", True),
                                  ("/usr/bin/python3 -Improvider", True),
                                  ('echo "$1"', False),
                                  ('echo "$(python3 -m provider)"', True),
                                  ('echo "$1" | bash', True),
                                  ("python3 -m unrelated", False)):
                with self.subTest(body=body):
                    (root / consumer).write_text(body)
                    readers = set()
                    list(stack.command_checks(root, root / provider, readers))
                    self.assertEqual(consumer in readers, related)
                    found = stack.prior_inputs(root, {consumer}, {provider, consumer}, {provider})
                    self.assertEqual(provider in found, related)

    def test_decoded_settings_and_computed_shell_dependencies(self):
        import stack
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = root / "tools"
            tools.mkdir()
            reader = tools / "test_reader.py"
            for call in ('open("settings" ".json")', r'Path("settings\x2ejson").read_text()'):
                reader.write_text("from pathlib import Path\n" + call)
                with self.subTest(call=call):
                    self.assertIn("tools/test_reader.py",
                                  set(stack.command_checks(root, tools / "settings.json")))
                    self.assertNotIn("tools/test_reader.py",
                                     set(stack.command_checks(root, tools / "other.json")))
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (lib / "consumer.sh").write_text('name=producer\nsource "$name.sh"\n')
            readers = set()
            list(stack.command_checks(root, lib / "producer.sh", readers))
            self.assertIn("templates/review/lib/consumer.sh", readers)

    def test_fixed_library_path_does_not_consume_every_sibling(self):
        import stack
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            lib = root / "templates/review/lib"
            lib.mkdir(parents=True)
            (root / "tools").mkdir()
            (lib / "common.sh").write_text("true\n")
            (lib / "consumer.sh").write_text('. "$LIB_DIR/common.sh"\n')
            def consumes(name):
                readers = set()
                list(stack.command_checks(root, lib / name, readers))
                return "templates/review/lib/consumer.sh" in readers
            self.assertTrue(consumes("common.sh"))
            self.assertFalse(consumes("other.sh"))
            (lib / "consumer.sh").write_text('. "$LIB_DIR/common.sh"; . "$LIB_DIR/$name.sh"\n')
            self.assertTrue(consumes("other.sh"))

    def test_settings_read_through_an_alias(self):
        import stack
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            tools = root / "tools"
            tools.mkdir()
            reader = tools / "test_reader.py"
            reader.write_text('from pathlib import Path\nPath("sta" "tus.txt").read_text()')
            settings = root / "settings.json"
            alias = root / "status.txt"
            alias.symlink_to("indirect")
            (root / "indirect").symlink_to(settings)
            for exists in (False, True):
                if exists:
                    settings.write_text("{}")
                with self.subTest(exists=exists):
                    self.assertIn("tools/test_reader.py", set(stack.command_checks(root, settings)))

    def test_shared_reader_paths(self):
        import stack
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "tools").mkdir()
            doc = root / "example.md"
            doc.write_text("ready")
            (root / "fixture.txt").symlink_to(doc)
            (root / "tools/test-health.sh").write_text("test -s fixture.txt")
            (root / "tools/test_reader.py").write_text(
                "prefix = 'example'\nn = '.md'\na = __loader__.get_data(prefix+n)")
            self.assertEqual(set(stack.command_checks(root, doc)),
                             {"tools/test-health.sh", "tools/test_reader.py"})

    def test_audited_fixture_does_not_import_its_example(self):
        import stack
        root = Path(__file__).resolve().parents[1]
        self.assertNotIn("tools/test_integration_gate.py",
                         set(stack.command_checks(root, root / "tools/test_item0.py")))

    def test_local_shell_reader_does_not_split_independent_documents(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2, documents=["README.md", "AGENTS.md"])
        (self.repo / "tools/test-health.sh").write_text("test -s fixture.txt\n")
        (self.repo / "fixture.txt").write_text("ready")
        self.commit("local fixture")
        base = self.git("rev-parse", "HEAD")
        heads = []
        for name in ("README.md", "AGENTS.md"):
            with (self.repo / name).open("a") as out:
                out.write("Clarification.\n")
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, heads, [self.result]*2), [range(2)])

    def test_restored_settings_do_not_hide_a_local_reader_failure(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        tools = self.repo / "tools"
        settings = tools / "settings.json"
        settings.write_text('{"ready":true}\n')
        (tools / "test-settings.sh").write_text("grep -q true tools/settings.json\n")
        self.commit("local settings contract")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "settings")
        heads = []
        for value in (False, True):
            settings.write_text(json.dumps(dict(ready=value)) + "\n")
            self.commit("settings change")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(base, heads, [self.result]*2)
            self.assertIn("tools/test-settings.sh", failure.exception.cmd)

    def test_restored_settings_do_not_hide_python_alias_failure(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        tools = self.repo / "tools"
        settings = tools / "settings.json"
        settings.write_text('{"ready":true}\n')
        (tools / "status.txt").symlink_to("settings.json")
        (tools / "test_alias.py").write_text(
            'import unittest\nfrom pathlib import Path\nclass Configuration(unittest.TestCase):\n'
            '    def test_settings(self): self.assertIn("true", Path("status.txt").read_text())\n')
        self.commit("local settings contract")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "settings")
        heads = []
        for value in (False, True):
            settings.write_text(json.dumps(dict(ready=value)) + "\n")
            self.commit("settings change")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(base, heads, [self.result]*2)
            self.assertIn("test_alias", failure.exception.cmd)

    def test_restored_settings_do_not_hide_linked_test_failure(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        tools = self.repo / "tools"
        settings = tools / "settings.json"
        settings.write_text('{"ready":true}\n')
        (tools / "test_alias.py").symlink_to("../reader.py")
        (tools.parent / "reader.py").write_text(
            'import unittest\nfrom pathlib import Path\nclass Configuration(unittest.TestCase):\n'
            '    def test_settings(self): self.assertIn("true", Path("settings.json").read_text())\n')
        self.commit("local settings contract")
        base = self.git("rev-parse", "HEAD")
        self.git("checkout", "-qb", "settings")
        heads = []
        for value in (False, True):
            settings.write_text(json.dumps(dict(ready=value)) + "\n")
            self.commit("settings change")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            with self.assertRaises(subprocess.CalledProcessError) as failure:
                stack.integration_ranges(base, heads, [self.result]*2)
            self.assertIn("test_alias", failure.exception.cmd)

    def test_linked_tests_only_use_their_own_checkout(self):
        import stack
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder) / "checkout"
            tools = root / "tools"
            tools.mkdir(parents=True)
            test = tools / "test-local.sh"
            test.symlink_to("../check.sh")
            with self.assertRaises(SystemExit):
                list(stack.linked_tests(root))
            (root / "check.sh").touch()
            self.assertEqual(list(stack.linked_tests(root)), ["tools/test-local.sh"])
            (root.parent / "other.py").touch()
            (tools / "test_external.py").symlink_to("../../other.py")
            with self.assertRaises(SystemExit):
                list(stack.linked_tests(root))

    def test_retired_shell_reader_through_merge_command(self):
        self.integration_heads(2)
        script = self.repo / "tools/test-retiring.sh"
        script.write_text('set -e\ntest -s AGENTS.md\necho checked-retiring >>"$LOG"\n')
        self.commit("existing reader")
        self.git("checkout", "-qb", "retirement")
        with (self.repo / "AGENTS.md").open("a") as out:
            out.write("Clarification.\n")
        self.commit("revise instructions")
        first = self.git("rev-parse", "HEAD")
        self.git("rm", "tools/test-retiring.sh")
        self.commit("retire reader")
        last = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.land_chain(True, [first, last])
        self.assertIn("checked-retiring", self.log.read_text().splitlines())

    def test_local_dynamic_reader_does_not_split_modules(self):
        self.shared_suffix(False, dynamic=True)

    def test_deleted_module_is_isolated_without_importing_missing_path(self):
        import stack
        from unittest.mock import patch
        self.integration_heads(2)
        base = self.git("rev-parse", "HEAD")
        self.git("rm", "tools/test_item0.py")
        self.commit("retire test")
        head = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "--detach", base)
        with patch.object(stack, "ROOT", self.repo), patch.dict(os.environ, self.env):
            self.assertEqual(stack.integration_ranges(base, [head], [self.result]), [range(1)])

    def test_checker_preserves_both_compatible_sides(self):
        self.land_chain(True, self.integration_heads(5, checker=2))
        # One pass on each side. The checker itself requires both versions.
        import runpy
        lines = self.log.read_text().splitlines()
        starts = [i for i, line in enumerate(lines) if line.startswith("report ")] + [len(lines)]
        checks = runpy.run_path(self.env["REAL_CHECK"])
        jobs = ["files", *checks["WAYS"]]
        faults = list(runpy.run_path(str(Path(__file__).with_name("faults.py")))["FAULTS"])
        for i, (start, end) in enumerate(zip(starts, starts[1:])):
            part = lines[start:end]
            for label, expected in (("scenario ", jobs), ("candidate ", jobs if i == 1 else []),
                                    ("mutation ", faults * (2 if i == 1 else 1))):
                self.assertCountEqual([row[len(label):] for row in part if row.startswith(label)],
                                      expected, (i, label))
        self.assertEqual([row for row in self.log.read_text().splitlines() if row.startswith("report ")],
                         ["report task 2", "report task 3", "report task 5"])
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 3)

    def test_missing_chain_evidence_runs_own_gate(self):
        self.land_chain(True, self.integration_heads(2), forget=True)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 3)

    def test_request_during_recovery_gate_stops_submission(self):
        self.land_chain(True, self.integration_heads(2), forget=True, late_review=True)

    def test_recover_after_middle_squash_before_issue_closure(self):
        self.land_chain(True, self.integration_heads(3), stop_before_close=2)
        self.assert_jobs(1)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 1)

    def test_resume_when_close_succeeded_but_confirmation_was_lost(self):
        self.land_chain(True, self.integration_heads(3), stop_after_close=3)
        self.assert_jobs(1)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 1)

    def land_chain(self, linked, heads=None, *, rejected=False, forget=False, reports=None, error=None,
                   completed_reports=None, missing_proof=None, review="", review_on_resume=False,
                   late_review=False, stop_before_close=None, stop_after_close=None):
        heads = heads or self.tip_fixture([(i, f"true # change {i}") for i in range(4)], warm=True)
        self.git("config", "standards.issues", "fixture/issues")
        home = self.repo.parent
        self.env["FIXTURE_TRACKER"] = "fixture/issues"
        issues = [str(100 + i * 7) for i in range(len(heads))]
        expected = {}

        def check_closed(count):
            tracker = json.loads(state.read_text())
            self.assertEqual(tracker["closures"], issues[:count])
            for i, issue in enumerate(issues):
                self.assertEqual(tracker["issues"][issue],
                                 expected[issue] if i < count else None)
            self.assertEqual(self.log.read_text().splitlines().count("closed")
                             if self.log.exists() else 0, count)

        remote = home / "remote.git"
        self.git("clone", "--bare", "-q", ".", str(remote))
        self.env["URL"] = str(remote)
        command = ["bash", "tools/merge.sh", "--stack"]
        base = self.git("rev-parse", "HEAD")
        for i, head in enumerate(heads, 1):
            report = home / f"step{i}"
            report.write_text(reports[i-1] if reports else f"task {i}")
            if i != missing_proof:
                self.record_comparison(base, head, report)
            expected[issues[i-1]] = report.read_bytes().hex()
            command.extend([str(i), head, issues[i-1], str(report)])
            base = head
        state = home / "state.json"
        state.write_text(json.dumps(dict(heads=heads, linked=linked, merged=[], closures=[],
                                         issues=dict.fromkeys(issues),
                                         review=review, late_log=str(self.log) if late_review else "",
                                         base=self.git("rev-parse", "HEAD"))))
        (home / "gh").write_text(r"""#!/usr/bin/env python3
import json, os, subprocess, sys
from pathlib import Path
url = os.environ["URL"]
state = Path(url).with_name("state.json")
data = json.loads(state.read_text())
heads, merged = data["heads"], data["merged"]
start = len(merged)
base = (merged or [data["base"]])[-1]
args = sys.argv[1:]
def git(*words):
    return subprocess.check_output(["git", *words], text=True).strip()
def pr(i):
    return dict(number=i+1, state="open", merged=False, draft=False,
                head=dict(ref=f"branch{i}", sha=heads[i], repo=dict(full_name="fixture/repo")),
                base=dict(ref="main" if i==start else f"branch{i-1}",
                          sha=base if i==start else os.getenv("OLD_PARENT", heads[i-1])
                          if not merged and i==1 else heads[i-1]))
if args[0]=="repo":
    print(url if "url" in args else "fixture/repo")
elif args[0]=="issue":
    issue = args[2]
    assert issue in data["issues"] and args[3:5]==["--repo", "fixture/issues"]
    if args[1]=="view":
        print("OPEN" if data["issues"][issue] is None else "CLOSED")
    else:
        assert args[1]=="close" and args[5]=="--body-file"
        assert list(data["issues"]).index(issue) < len(merged)
        if os.getenv("STOP_BEFORE_CLOSE")==issue:
            sys.exit(1)
        data["closures"].append(issue)
        data["issues"][issue] = Path(args[6]).read_bytes().hex()
        state.write_text(json.dumps(data))
elif args[0]=="pr":
    i = int(args[2])-1
    row = pr(i)
    fields = args[4]
    if fields=="baseRefName":
        print(row["base"]["ref"])
    elif fields=="mergeCommit":
        print(merged[i])
    elif fields=="headRefOid,baseRefName" and "-q" in args:
        print(heads[i]+"\tmain")
    elif fields=="headRefOid,headRefName,baseRefName":
        print(heads[i], f"branch{i}", "main")
    else:
        log = Path(data["late_log"])
        late = i == 0 and log.is_file() and log.read_text().splitlines().count("gate") >= 2
        print(json.dumps(dict(state="MERGED" if i<start else "OPEN", headRefOid=heads[i],
              baseRefName="main" if i<=start else row["base"]["ref"], headRefName=row["head"]["ref"],
              mergeCommit=dict(oid=merged[i]) if i<start else None, isDraft=False,
              isCrossRepository=False, statusCheckRollup=[],
              reviewDecision="CHANGES_REQUESTED" if late else data.get("decision","") if i==1 else "",
              latestReviews=[dict(state=data["review"])] if i==1 and data["review"] else [])))
elif args[1].endswith("/reviews"):
    print("[[]]")
elif args[1].endswith("/stacks"):
    assert not data["linked"] and not merged and args[2:4]==["--method","POST"]
    assert args[4:]==[arg for n in range(1,len(heads)+1) for arg in ("-F",f"pull_requests[]={n}")]
    data["linked"] = True
    state.write_text(json.dumps(data))
    print('{"number":7}')
elif "stacks?" in args[1] and not data["linked"]:
    print("[]")
elif "stacks?" in args[1]:
    print('[{"number":7,"open":true}]')
elif args[1].endswith("stacks/7"):
    rows = [pr(i) for i in range(start,len(heads))]
    if os.getenv("OLD_PARENT"):
        for member in rows:
            member["head"].pop("repo")
    print(json.dumps(dict(number=7, open=True, base=dict(ref="main"), pull_requests=rows)))
elif args[1].endswith("/merge-async"):
    assert int(args[1].split("/")[-2])==start+1 and "sha="+heads[start] in args
    assert os.environ["STACK_UPPER"]==",".join(heads[start+1:])
    if not data.get("interrupted"):
        data["interrupted"] = True
        state.write_text(json.dumps(data))
        sys.exit(1)
    parent = git("--git-dir", url, "commit-tree", heads[start]+"^{tree}", "-p", base, "-m", "squash")
    merged.append(parent)
    git("--git-dir", url, "update-ref", "refs/heads/main", parent)
    for j in range(start+1,len(heads)):
        parent = git("--git-dir", url, "commit-tree", heads[j]+"^{tree}", "-p", parent, "-m", "rewrite")
        heads[j] = parent
        git("--git-dir", url, "update-ref", f"refs/heads/update{start}-{j}", parent)
    state.write_text(json.dumps(data))
    print('{"status":"merged"}')
else:
    i = int(args[1].split("/")[-1])-1
    row = pr(i)
    if i<start:
        row.update(merged=True, state="closed", base=dict(ref="main",sha=merged[i-1] if i else data["base"]))
    print(json.dumps(row))
""")
        diagnostic = self.invoke(*command, succeeds=False)
        if error:
            self.assertIn(error, diagnostic)
        interrupted = json.loads(state.read_text())
        check_closed(0)
        if rejected:
            self.assertFalse(interrupted["merged"])
            self.assertFalse(interrupted.get("interrupted"))
            if completed_reports is None:
                self.assertFalse(self.log.exists())
            else:
                self.assertEqual([line for line in self.log.read_text().splitlines()
                                  if line.startswith("report ")], completed_reports)
            return
        if forget:
            evidence, = (self.repo / ".git/stack-gates/chains").iterdir()
            evidence.unlink()
        self.assertTrue(interrupted["linked"], diagnostic)
        self.assertTrue(interrupted.get("interrupted"), diagnostic)
        self.assertEqual(interrupted["merged"], [])
        if late_review:
            blocked = self.invoke(*command, succeeds=False)
            self.assertIn("PR 1: changes requested", blocked)
            self.assertEqual(json.loads(state.read_text())["merged"], [])
            check_closed(0)
            return
        if review_on_resume:
            interrupted["decision"] = "REVIEW_REQUIRED"
            state.write_text(json.dumps(interrupted))
            blocked = self.invoke(*command, succeeds=False)
            self.assertIn("PR 2: approval required", blocked)
            self.assertEqual(json.loads(state.read_text())["merged"], [])
            check_closed(0)
            interrupted["decision"] = "APPROVED"
            state.write_text(json.dumps(interrupted))
        stop = stop_before_close or stop_after_close
        if stop:
            point = "STOP_BEFORE_CLOSE" if stop_before_close else "STOP_AFTER_CLOSE"
            self.env[point] = issues[stop-1]
            diagnostic = self.invoke(*command, succeeds=False)
            del self.env[point]
            self.assertIn("MERGED, closure unconfirmed", diagnostic)
            partial = json.loads(state.read_text())["merged"]
            self.assertEqual(len(partial), stop)
            check_closed(stop-1 if stop_before_close else stop)
        self.invoke(*command)
        check_closed(len(heads))
        self.invoke(*command)
        check_closed(len(heads))
        merged = json.loads(state.read_text())["merged"]
        self.assertEqual(len(merged), len(heads))
        self.assertEqual(self.log.read_text().splitlines().count("closed"), len(heads))
        for commit, head in zip(merged, heads):
            self.assertEqual(self.git("rev-parse", commit+"^{tree}"), self.git("rev-parse", head+"^{tree}"))

    def test_long_chain_recovers_real_squashes(self):
        from unittest.mock import patch
        import stack
        heads = self.tip_fixture([(i, f"true # change {i}") for i in range(3)], warm=True)
        base = self.git("rev-parse", "HEAD")
        self.git("config", "standards.issues", "fixture/issues")
        args, closed, landed = [], [], []
        for i, head in enumerate(heads):
            report = self.repo.parent / f"report{i}"
            report.write_text(f"result {i}")
            self.record_comparison(heads[i-1] if i else base, head, report)
            args.extend((str(i+1), head, str(i+10), str(report)))
        current = base
        updated = heads.copy()
        real_output = stack.output

        def output(command, *words):
            if command != "gh":
                return real_output(command, *words)
            if words[0] == "repo":
                return str(self.repo) if words[3] == "url" else "fixture/repo"
            if words[0] == "api":
                if words[1].endswith("/reviews"):
                    return "[[]]"
                if "?" in words[1]:
                    return '[{"number":7,"open":true}]'
                parent, name, rows = current, "main", []
                for i in range(len(landed), len(heads)):
                    row = dict(state="open", number=i+1, base=dict(ref=name, sha=parent),
                               head=dict(ref=f"branch{i}", sha=updated[i]))
                    rows.append(row)
                    name, parent = f"branch{i}", updated[i]
                return json.dumps(dict(open=True, number=7, base=dict(ref="main"), pull_requests=rows))
            if words[0] == "issue":
                return "CLOSED" if words[2] in closed else "OPEN"
            self.assertEqual(words[:2], ("pr", "view"))
            i = int(words[2])-1
            if i < len(landed):
                return json.dumps(dict(state="MERGED", headRefOid=updated[i], baseRefName="main",
                                       mergeCommit=dict(oid=landed[i])))
            return json.dumps(dict(state="OPEN", headRefOid=updated[i], headRefName=f"branch{i}",
                                   baseRefName="main" if i == len(landed) else f"branch{i-1}",
                                   isDraft=False, isCrossRepository=False, statusCheckRollup=[],
                                   reviewDecision="", latestReviews=[]))

        def publish(root, parent, head, branch, name, step, upper, chain):
            nonlocal current
            i = len(landed)
            self.assertEqual(step[0], str(i+1))
            self.assertEqual((parent, head), (current, updated[i]))
            if upper:
                with tempfile.TemporaryDirectory() as work:
                    for part, rev in (("base", parent), ("change", head)):
                        dest = Path(work) / part
                        dest.mkdir()
                        stack.unpack(rev, dest)
                    with patch.object(stack, "ROOT", root), patch.dict(
                            os.environ, STACK_HEAD=head, STACK_BASE=parent):
                        stack.check_lower(parent, head, upper, Path(work))
            current = self.git("commit-tree", head+"^{tree}", "-p", current, "-m", "squash")
            landed.append(current)
            parent = current
            for j in range(i+1, len(heads)):
                updated[j] = self.git("commit-tree", heads[j]+"^{tree}", "-p", parent, "-m", "rewrite")
                parent = updated[j]
            if i == 1:
                raise SystemExit("lost connection")
            closed.append(step[1])

        with patch.dict(os.environ, self.env), patch.object(stack, "ROOT", self.repo), \
                patch.object(stack, "output", output), patch.object(stack, "land", publish), \
                patch.object(stack, "early", return_value=True), patch.object(stack, "tip", side_effect=lambda *_: current):
            with patch.object(stack, "land", side_effect=SystemExit("offline")):
                with self.assertRaisesRegex(SystemExit, "offline"):
                    stack.main("--stack", *args)
            updated[1] = self.git("commit-tree", heads[0]+"^{tree}", "-p", heads[0], "-m", "changed")
            with self.assertRaisesRegex(SystemExit, "Rewritten change differs"):
                stack.main("--stack", *args)
            updated[1] = heads[1]
            proof = self.repo / ".git/unseen/steps" / self.git("rev-parse", heads[1]+"^{tree}")
            original = proof.read_bytes()
            proof.write_text(json.dumps(dict(json.loads(original), base=self.git("rev-parse", base+"^{tree}"))))
            with self.assertRaisesRegex(SystemExit, "comparison inputs changed"):
                stack.main("--stack", *args)
            self.assertEqual((landed, closed), ([], []))
            proof.write_bytes(original)
            with self.assertRaisesRegex(SystemExit, "lost connection"):
                stack.main("--stack", *args)
            self.git("merge", "--ff-only", current)
            stack.main("--stack", *args)
            stack.main("--stack", *args)
        self.assertEqual(len(landed), 3)
        self.assertEqual(closed, ["10", "12"])
        self.assertEqual(self.log.read_text().splitlines().count("closed"), 1)
        self.assertEqual((self.repo.parent/"log.closed").read_text(), "result 1")
        self.assertEqual(self.git("rev-parse", current+"^{tree}"), self.git("rev-parse", heads[-1]+"^{tree}"))

    def test_missing_middle_group_prevents_first_merge(self):
        heads = self.tip_fixture([(2, f"true # change {i}") for i in range(3)], warm=True)
        for i, head in enumerate(heads):
            task = self.repo.parent / f"task{i}"
            task.write_text(f"task {i}")
            self.record_comparison(heads[i-1] if i else "main", head, task)
        cache = self.repo / ".git/selftest/groups"
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads[:1])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads[2:])
        prior = set(cache.iterdir())
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads)
        middle, = [p for p in set(cache.iterdir())-prior if not p.suffix and p.name.startswith("review-p2-")]
        self.env.update(STACK_BASE=self.git("rev-parse", "HEAD"), STACK_HEAD=heads[0])
        def admit(root, succeeds):
            path = Path(root)
            (path/"change").mkdir()
            self.invoke("python3", "-B", "-c",
                        "import sys; sys.path.insert(0,'tools'); import stack; stack.unpack(*sys.argv[1:])",
                        heads[0], str(path/"change"))
            # Exercise the actual admission decision including a valid lower pass.
            shell = (self.repo / "tools/merge.sh").read_text()
            start = shell.index('key="$(tools/scripts-key.sh "$work/change")')
            block = shell[start:shell.index("# What a release", start)]
            self.env["STACK_UPPER"] = ",".join(heads[1:])
            self.invoke("bash", "-c", 'stop() { echo "$1"; exit 1; }; '
                        'base=$STACK_BASE; head=$STACK_HEAD; work=$1; ' + block,
                        "test", root, succeeds=succeeds)
        with tempfile.TemporaryDirectory() as work:
            admit(work, True)
        # Losing the tip's group file must not discard the exact full tip pass.
        candidates = [p for p in prior if not p.suffix and p.name.startswith("review-p2-")]
        for candidate in candidates:
            candidate.unlink()
        with tempfile.TemporaryDirectory() as work:
            admit(work, True)
        middle.unlink()
        with tempfile.TemporaryDirectory() as work:
            admit(work, False)

    def project_series(self):
        """Count dispatches without performing the work inside each group."""
        source = Path(__file__).resolve().parents[1]
        for folder in ("templates", "tools", ".claude/hooks", ".githooks"):
            shutil.copytree(source / folder, self.repo / folder, dirs_exist_ok=True,
                            symlinks=True, ignore=shutil.ignore_patterns("__pycache__", "preflight.py"))
        for file in ("update.sh", "VERSION"):
            shutil.copy2(source / file, self.repo)
        script = self.repo / "templates/review/lib/selftest.sh"
        body = script.read_text()
        # The real runner assembles and fingerprints every program. In this disposable
        # repository replace execution with a count at the boundary of each worker.
        body = body.replace("# suite: fixtures\n", "# suite: fixtures\nif false; then\n")
        body += f'\nfi\necho "$(basename "$WORK")" >>"{self.log}"\n'
        script.write_text(body)
        self.commit("production group declarations")
        return script, body

    def test_nine_independent_changes_with_project_declarations(self):
        script, _ = self.project_series()
        self.invoke(str(script))
        groups = self.log.read_text().splitlines()
        self.assertEqual(len(set(groups)), 25)
        self.log.unlink()
        self.git("checkout", "-qb", "series")
        heads = []
        for path in ("templates/agents/example", ".githooks/example", "tools/evals/example",
                     "tools/stand-ins/gh", "README.md", "examples/one", "notes/two",
                     "standards/three.md", "requirements/four.md"):
            target = self.repo / path
            target.parent.mkdir(parents=True, exist_ok=True)
            with target.open("a") as out:
                out.write("\n# independent change\n")
            self.commit(path)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads)
        # The ten review parts retain their verified inputs from main.
        changed = [name for name in groups if not name.startswith("review-")]
        self.assertEqual(len(changed), 15)
        self.assertCountEqual(self.log.read_text().splitlines(), changed)
        records = self.repo / ".git/selftest"
        self.assertEqual(sum(p.is_file() for p in records.iterdir()), 2)

    def test_dispatch_with_project_declarations(self):
        script, body = self.project_series()
        self.git("checkout", "-qb", "series")
        heads = []
        for part in ("triage", "harness"):
            marker = f"# part: {part}\n"
            self.assertEqual(body.count(marker), 1)
            body = body.replace(marker, marker + "true # independent change\n")
            script.write_text(body)
            self.commit(part)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads)
        workers = self.log.read_text().splitlines()
        self.assertEqual(len(set(workers)), 25)
        # setup receives all of selftest.sh, so both versions matter even though
        # the two changed parts are independent. The cold harness also needs both.
        self.assertCountEqual(workers, [*set(workers), "setup-work", "review-harness-work"])

    def test_tip_dispatch(self):
        heads = self.tip_fixture([(n, f"true # change {n}") for n in range(9)])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads)
        self.assertCountEqual(self.log.read_text().splitlines(),
                              [f"p{n}" for n in range(1, 9)] +
                              [f"p{n}" for n in range(21)] + ["publish", "setup", "update", "tools"])
        self.assertEqual(len([s for s in (self.repo / ".git/selftest").iterdir() if s.is_file()]), 1)

    def test_warm_tip_cannot_skip_its_own_source_rules(self):
        heads = self.tip_fixture([(1, "true # lower")])
        self.git("checkout", "-q", "series")
        source = self.repo / "tools/preflight.py"
        source.write_text(source.read_text() + """
if __name__ == "__main__":
    import pathlib, sys
    sys.exit(int((pathlib.Path(sys.argv[1]) / "reject").exists()))
""")
        self.commit("check a document outside suite inputs")
        first = self.git("rev-parse", "HEAD")
        (self.repo / "reject").touch()
        self.commit("document violates the rule")
        revised = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, first)
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, revised, succeeds=False)

    def test_resume_verified_tip_without_another_suite_dispatch(self):
        heads = self.tip_fixture([(n, f"true # change {n}") for n in range(3)])

        def check(expected):
            result = subprocess.run(["bash", "tools/merge.sh", "--check-stack", *heads],
                                    cwd=self.repo, env=self.env, capture_output=True,
                                    text=True, timeout=180, check=True)
            dispatches = [line for line in result.stdout.splitlines() if line.startswith("Checking ")]
            self.assertEqual(dispatches, ["Checking " + heads[-1]] if expected else [])

        check(True)
        pending = self.retry_marker(heads[:1])
        pending.parent.mkdir(exist_ok=True)
        pending.write_text("review-p0")
        check(False)
        self.assertFalse(pending.exists())
        cache = self.repo / ".git/selftest"
        record, = [path for path in cache.iterdir() if path.is_file()]
        record.write_bytes(record.read_bytes().rstrip(b"\n"))
        previous = self.env.get("EVAL_PROVIDER")
        self.env["EVAL_PROVIDER"] = "codex" if previous != "codex" else "claude"
        check(True)
        check(False)
        if previous is None:
            self.env.pop("EVAL_PROVIDER")
        else:
            self.env["EVAL_PROVIDER"] = previous
        check(True)
        check(False)

    def test_tip_with_only_the_full_base_pass(self):
        heads = self.tip_fixture([(n, f"true # change {n}") for n in range(9)], warm=True)
        cache = self.repo / ".git/selftest"
        (cache / "groups").rename(self.repo.parent / "old-groups")
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads)
        self.assertCountEqual(self.log.read_text().splitlines(),
                              [f"p{n}" for n in range(21)] + ["publish", "setup", "update", "tools"])
        self.assertEqual(len([s for s in cache.iterdir() if s.is_file()]), 2)

    def test_damaged_base_pass_cannot_replace_missing_groups(self):
        heads = self.tip_fixture([(1, "true # earlier"), (2, "true # later")], warm=True)
        cache = self.repo / ".git/selftest"
        (cache / "groups").rename(self.repo.parent / "old-groups")
        receipt, = [s for s in cache.iterdir() if s.is_file()]
        receipt.write_bytes(receipt.read_bytes()[:16])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads)
        self.assertEqual(self.log.read_text().splitlines().count("p2"), 2)

    def test_first_step_repairs_unreadable_base(self):
        self.tip_fixture([])
        link = self.repo / ".claude/missing"
        link.symlink_to("absent")
        self.commit("dangling input")
        self.git("checkout", "-qb", "repair")
        link.unlink()
        heads = self.write_series([(1, "true # repair"), (2, "true # later")])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads)
        self.assertEqual(self.log.read_text().splitlines().count("p2"), 2)

    def test_tip_warm_dispatch(self):
        heads = self.tip_fixture([(n, f"true # change {n}") for n in range(9)], warm=True)
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads)
        self.assertCountEqual(self.log.read_text().splitlines(), [f"p{n}" for n in range(9)])

    def test_tip_cannot_assume_a_green_base(self):
        heads = self.tip_fixture([(2, "true # lower"), (1, "true # repair")], broken=1)
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines().count("p1"), 2)

    def test_tip_cannot_hide_a_broken_launcher(self):
        heads = self.tip_fixture([(1, "true # lower")])
        self.git("checkout", "-q", "series")
        script = self.repo / "templates/review/lib/selftest.sh"
        body = script.read_text()
        script.write_text(body.replace("#!/bin/bash -p", "#!/bin/bash -p\nexit 1", 1))
        self.commit("broken launcher")
        lower = self.git("rev-parse", "HEAD")
        script.write_text(body)
        self.commit("repair launcher")
        upper = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.invoke("bash", "tools/merge.sh", "--check-stack", lower, upper, succeeds=False)
        self.assertFalse(self.log.exists())

    def retry_marker(self, prefix):
        key = hashlib.sha256(json.dumps([self.git("rev-parse", "main"), *prefix]).encode())
        return self.repo / ".git/stack-retries" / key.hexdigest()

    def test_tip_retries_failed_incompatible_step_first(self):
        heads = self.tip_fixture([(1, "true # lower"), (2, "true # upper")])
        self.git("checkout", "-q", "series")
        script = self.repo / "templates/review/lib/selftest.sh"
        script.write_text("#!/bin/sh\nexit 1\n")
        self.commit("changed launcher")
        bad = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        pending = self.retry_marker([*heads, bad])
        pending.parent.mkdir(exist_ok=True)
        pending.write_text("")
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, bad, succeeds=False)
        self.assertFalse(self.log.exists())
        self.assertEqual(pending.read_text(), "")

    def test_tip_retries_failed_supplement_before_other_steps(self):
        heads = self.tip_fixture([(2, "exit 1"), (2, "exit 2"), (2, "true # fixed")], warm=True)
        pending = self.retry_marker(heads[:2])
        pending.parent.mkdir(exist_ok=True)
        pending.write_text("review-p2")
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertEqual(pending.read_text(), "review-p2")
        self.assertEqual(self.log.read_text().splitlines(), ["p2"])

    def test_retry_failed_intermediate_before_new_tip_work(self):
        heads = self.tip_fixture([(2, "exit 1"), (2, "true # masked")], warm=True)
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines(), ["p2", "p2"])
        self.log.unlink()
        # A sibling passed the same group name with different inputs.
        (self.repo / ".git/selftest/groups/review-p2.pending").unlink(missing_ok=True)
        self.git("checkout", "-q", "series")
        more = self.write_series([(3, "true # unrelated")])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, *more, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines(), ["p2"])

    def changed_parts(self, command):
        heads = self.tip_fixture([(0, "true # lower")], warm=True)
        self.git("checkout", "-q", "series")
        script = self.repo / "templates/review/lib/selftest.sh"
        old = script.read_text()
        extra = f"echo extra >>'{self.log}'\n{command}\n"
        for name in ("extra", "renamed", ""):
            block = f"# part: {name}\n{extra}" if name else ""
            script.write_text(old.replace("# suite: publish", block + "# suite: publish"))
            self.commit("change parts " + name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        return heads

    def test_tip_tracks_parts_added_renamed_then_removed(self):
        heads = self.changed_parts("true")
        result = subprocess.run(["bash", "tools/merge.sh", "--check-stack", *heads],
                                cwd=self.repo, env=self.env, capture_output=True,
                                text=True, timeout=180, check=True)
        self.assertEqual([line for line in result.stdout.splitlines()
                          if line.startswith("Checking ")], ["Checking " + heads[-1]])
        self.assertCountEqual(self.log.read_text().splitlines(), ["p0", "extra", "extra"])

    def test_removed_part_cannot_hide_a_failure(self):
        heads = self.changed_parts("exit 1")
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines(), ["p0", "extra"])

    def test_documented_launcher_runs_once_for_five_changes(self):
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        lib = self.repo / "templates/review/lib"
        runner = lib / "selftest_groups.py"
        runner.write_text(runner.read_text() + "\n# Scheduling notes.\n")
        script = lib / "selftest.sh"
        script.write_text(script.read_text().replace("# suite: fixtures", "# Notes\n# suite: fixtures"))
        heads = []
        for n in range(5):
            (self.repo / "README.md").write_text(str(n))
            self.commit(f"example {n}")
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        result = subprocess.run(["bash", "tools/merge.sh", "--check-stack", *heads],
                                cwd=self.repo, env=self.env, capture_output=True,
                                text=True, timeout=180, check=True)
        self.assertEqual([line for line in result.stdout.splitlines()
                          if line.startswith("Checking ")], ["Checking " + heads[-1]])
        self.assertEqual(len(self.log.read_text().splitlines()), 25)

    def test_inherited_python_guard_still_rejects_middle(self):
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        runner = self.repo / "templates/review/lib/selftest_groups.py"
        guard = ('    if "true # bad-middle" in (ROOT / SCRIPT).read_text():\n'
                 '        Path(os.environ["LOG"]).write_text("rejected\\n")\n'
                 '        raise SystemExit(1)\n')
        runner.write_text(runner.read_text().replace("    if ROOT !=", guard + "    if ROOT !=", 1))
        heads = self.write_series([(1, "true # bad-middle"), (1, "true # repair")])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertIn("rejected", self.log.read_text().splitlines())

    def changed_launcher_chain(self):
        heads = self.tip_fixture([(1, "true # lower"), (2, "true # upper")], warm=True)
        self.git("checkout", "-q", "series")
        script = self.repo / "templates/review/lib/selftest.sh"
        old = script.read_text()
        script.write_text(old.replace("\nstarted_at()", '\ntest -r "$LIB_DIR/selftest.sh" || exit 1\nstarted_at()', 1))
        self.commit("change launcher")
        heads.append(self.git("rev-parse", "HEAD"))
        script.write_text(old)
        heads.extend(self.write_series([(3, "true # restored"), (4, "true # last")]))
        return heads

    def test_inherited_launcher_stops_at_failing_tip_before_lower_work(self):
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        script = self.repo / "templates/review/lib/selftest.sh"
        script.write_text(script.read_text().replace("\nstarted_at()",
                          '\ntest -r "$LIB_DIR/selftest.sh" || exit 1\nstarted_at()', 1))
        heads = self.write_series([(1, "true # lower"), (2, "true # middle"), (3, "exit 1")])
        result = subprocess.run(["bash", "tools/merge.sh", "--check-stack", *heads],
                                cwd=self.repo, env=self.env, capture_output=True,
                                text=True, timeout=180)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual([line for line in result.stdout.splitlines()
                          if line.startswith("Checking ")], ["Checking " + heads[-1]])
        self.assertEqual(self.log.read_text().splitlines().count("p3"), 1)
        self.assertTrue((self.retry_marker(heads)).exists())

    def test_inherited_launcher_cannot_hide_a_lower_failure(self):
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        script = self.repo / "templates/review/lib/selftest.sh"
        guard = """grep -q '^true # bad-middle$' "$LIB_DIR/selftest.sh" && { echo rejected >>"$LOG"; exit 1; }"""
        script.write_text(script.read_text().replace("\nstarted_at()", "\n" + guard + "\nstarted_at()", 1))
        heads = self.write_series([(1, "true # bad-middle"), (1, "true # repair")])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertIn("rejected", self.log.read_text().splitlines())

    def test_runner_change_does_not_split_compatible_neighbours(self):
        heads = self.changed_launcher_chain()
        result = subprocess.run(["bash", "tools/merge.sh", "--check-stack", *heads],
                                cwd=self.repo, env=self.env, capture_output=True,
                                text=True, timeout=180, check=True)
        self.assertEqual([line for line in result.stdout.splitlines()
                          if line.startswith("Checking ")],
                         ["Checking " + heads[i] for i in (1, 2, 4)])

    def changed_source_check(self, reject=False):
        (self.repo / "tools/faults.py").touch()
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        source = self.repo / "tools/preflight.py"
        source.write_text(source.read_text() + """
if __name__ == "__main__":
    import pathlib, sys
    body = (pathlib.Path(sys.argv[1]) / "templates/review/lib/selftest.sh").read_text()
    sys.exit(1 if "bad-middle" in body else 0)
""")
        return self.write_series([(1, "true # one"),
                                  (2, "true # bad-middle" if reject else "true # two"),
                                  (2, "true # final")])

    def test_previous_source_check_catches_rollback_before_publication(self):
        (self.repo / "tools/faults.py").touch()
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        source = self.repo / "tools/preflight.py"
        original = source.read_text()
        source.write_text(original + """
if __name__ == "__main__":
    import pathlib, sys
    sys.exit(int((pathlib.Path(sys.argv[1]) / "reject").exists()))
""")
        self.commit("add admission check")
        first = self.git("rev-parse", "HEAD")
        source.write_text(original)
        (self.repo / "reject").touch()
        self.commit("restore original checks")
        second = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.invoke("bash", "tools/merge.sh", "--check-stack", first, second, succeeds=False)
        self.assertFalse(self.log.exists())

    def test_land_new_launcher_then_inherited_source_check(self):
        (self.repo / "tools/faults.py").touch()
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        script = self.repo / "templates/review/lib/selftest.sh"
        script.write_text(script.read_text().replace("\nstarted_at()", '\ntest -r "$LIB_DIR/selftest.sh" || exit 1\nstarted_at()', 1))
        self.commit("change launcher")
        first = self.git("rev-parse", "HEAD")
        source = self.repo / "tools/preflight.py"
        source.write_text(source.read_text() + "# revised source checks\n")
        tail = self.write_series([(1, "true # one"), (2, "true # two")])
        self.land_chain(linked=True, heads=[first, *tail])

    def test_land_inherited_source_check(self):
        self.land_chain(linked=True, heads=self.changed_source_check())

    def test_inherited_source_check_does_not_repeat_the_suite(self):
        heads = self.changed_source_check()
        result = subprocess.run(["bash", "tools/merge.sh", "--check-stack", *heads],
                                cwd=self.repo, env=self.env, capture_output=True,
                                text=True, timeout=180, check=True)
        self.assertEqual([line for line in result.stdout.splitlines()
                          if line.startswith("Checking ")], ["Checking " + heads[-1]])

        base = self.git("rev-parse", "HEAD")
        for i, head in enumerate(heads):
            task = self.repo.parent / f"task{i}"
            task.write_text(f"task {i}")
            self.record_comparison(heads[i-1] if i else base, head, task)
        self.env.update(STACK_BASE=base, STACK_HEAD=heads[0])

        def admit(expected):
            with tempfile.TemporaryDirectory() as work:
                change = Path(work) / "change"
                change.mkdir()
                self.invoke("python3", "-B", "-c",
                            "import sys; sys.path.insert(0,'tools'); import stack; stack.unpack(*sys.argv[1:])",
                            heads[0], str(change))
                self.invoke("python3", "-B", "tools/stack.py", "--check-lower", base,
                            heads[0], ",".join(heads[1:]), work, succeeds=expected)

        admit(True)
        records = list((self.repo / ".git/stack-source-checks").iterdir())
        self.assertEqual(len(records), 2)
        records[0].write_bytes(records[1].read_bytes())
        admit(False)

    def test_inherited_source_check_rejects_bad_middle_even_when_tip_passes(self):
        heads = self.changed_source_check(reject=True)
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)

    def test_inherited_manifest_uses_one_tip(self):
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        manifest = self.repo / "templates/review/selftest-inputs.json"
        suites = json.loads(manifest.read_text())
        suites["update"]["files"] = ["VERSION"]
        manifest.write_text(json.dumps(suites))
        heads = self.write_series([(n, f"true # change {n}") for n in range(3)])
        result = subprocess.run(["bash", "tools/merge.sh", "--check-stack", *heads],
                                cwd=self.repo, env=self.env, capture_output=True,
                                text=True, timeout=180, check=True)
        self.assertEqual([line for line in result.stdout.splitlines()
                          if line.startswith("Checking ")], ["Checking " + heads[-1]])
        self.assertEqual(self.log.read_text().splitlines().count("update"), 1)

    def test_manifest_cannot_hide_a_missing_input(self):
        self.tip_fixture([])
        self.git("checkout", "-q", "series")
        lib = self.repo / "templates/review/lib"
        script = lib / "selftest.sh"
        check = 'test -f "$LIB_DIR/../../../VERSION" || exit 1'
        script.write_text(script.read_text().replace("# suite: tools", check + "\n# suite: tools"))
        self.commit("requires a declared input")
        first = self.git("rev-parse", "HEAD")
        manifest = lib.parent / "selftest-inputs.json"
        suites = json.loads(manifest.read_text())
        suites["update"]["files"] = ["VERSION"]
        manifest.write_text(json.dumps(suites))
        self.commit("provide the missing input")
        last = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "main")
        self.invoke("bash", "tools/merge.sh", "--check-stack", first, last, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines().count("update"), 2)

    def test_tip_masks_failure_across_files(self):
        self.tip_fixture([])
        manifest = self.repo / "templates/review/selftest-inputs.json"
        suites = json.loads(manifest.read_text())
        suites["update"]["files"] = ["update.sh", "VERSION"]
        manifest.write_text(json.dumps(suites))
        script = self.repo / "templates/review/lib/selftest.sh"
        check = 'cmp "$LIB_DIR/../../../update.sh" "$LIB_DIR/../../../VERSION" || exit 1'
        script.write_text(script.read_text().replace("# suite: tools", check + "\n# suite: tools"))
        self.commit("check that two settings match")
        self.git("checkout", "-qb", "settings")
        heads = []
        for name in ("update.sh", "VERSION"):
            (self.repo / name).write_text("new")
            self.commit(name)
            heads.append(self.git("rev-parse", "HEAD"))
        self.git("checkout", "-q", "main")
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines().count("update"), 2)
        self.assertEqual(len(self.log.read_text().splitlines()), 26)

    def test_tip_masks_failure(self):
        heads = self.tip_fixture([(2, "exit 1"), (2, "true # fixed")])
        self.invoke("bash", "tools/merge.sh", "--check-stack", *heads, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines().count("p2"), 2)
        self.assertEqual(len(self.log.read_text().splitlines()), 26)

    def test_replaced_commit_uses_original_tree(self):
        head = self.env["HEAD_ID"]
        expected = self.git("rev-parse", head + "^{tree}")
        self.git("replace", head, "main")
        self.assertEqual((self.export() / "input").read_text(), "a")
        self.invoke("python3", "-B", "-c",
                    "import sys; sys.path.insert(0, 'tools'); import stack; "
                    "assert stack.tree(sys.argv[1]) == sys.argv[2]", head, expected)

    def test_export_refuses_link_parent(self):
        target = self.repo.parent / "export"
        target.mkdir()
        (target / "tools").symlink_to(self.repo.parent)
        self.invoke("python3", "-B", "-c",
                    "import sys; sys.path.insert(0, 'tools'); import stack; stack.unpack(*sys.argv[1:])",
                    self.env["HEAD_ID"], str(target), succeeds=False)
        self.assertFalse((self.repo.parent / "stack.py").exists())

    def test_archive_mode_ignores_personal_settings(self):
        self.git("config", "tar.umask", "0100")
        target = self.export()
        self.assertTrue((target / "tools/merge.sh").stat().st_mode & 0o100)

    def test_archive_ignores_personal_tar_options(self):
        tar = self.repo.parent / "tar"
        tar.write_text('#!/bin/sh\ntest -z "$TAR_OPTIONS" || exit 1\n'
                       f'exec "{shutil.which("tar")}" "$@"\n')
        tar.chmod(0o700)
        self.env["TAR_OPTIONS"] = "--exclude=input"
        self.assertEqual((self.export() / "input").read_text(), "a")

    def test_export_preserves_blob_bytes(self):
        expected = (self.repo / "tools/merge.sh").read_bytes()
        self.git("config", "core.autocrlf", "true")
        self.assertEqual((self.export() / "tools/merge.sh").read_bytes(), expected)

    def test_checkout_preserves_blob_bytes(self):
        self.git("config", "core.autocrlf", "true")
        alternate = self.repo.parent / "caller-index"
        self.env["GIT_INDEX_FILE"] = str(alternate)
        self.invoke("python3", "-B", "-c", """
import sys
from pathlib import Path
sys.path.insert(0, 'tools')
import stack
with stack.checkout(Path.cwd().parent, 'trial', sys.argv[1]) as root:
    assert (root / 'tools/merge.sh').read_bytes() == Path('tools/merge.sh').read_bytes()
    assert not stack.output('git', '-C', root, 'status', '--porcelain')
""", self.env["HEAD_ID"])
        self.assertFalse(alternate.exists())

    def test_incomplete_export(self):
        git = self.repo.parent / "git"
        git.write_text('#!/bin/sh\ncase " $* " in *" cat-file "*) exit 0;; esac\n'
                       f'exec "{shutil.which("git")}" "$@"\n')
        git.chmod(0o700)
        self.export(succeeds=False)

    def test_personal_attributes_cannot_drop_inputs(self):
        attributes = self.repo.parent / "attributes"
        attributes.write_text("input export-ignore\n")
        config = self.repo.parent / "config"
        config.write_text(f'[core]\n    attributesFile = "{attributes}"\n')
        (self.repo / ".git/info/attributes").write_text("input export-ignore\n")
        self.env.update(GIT_CONFIG_GLOBAL=str(config), EXPECT_INPUT="1")
        self.invoke(*self.merge)
        self.assertIn("gate", self.log.read_text())

    def test_ordered_landing_reuses_both_steps_after_interruption(self):
        lower = self.env["HEAD_ID"]
        self.git("checkout", "-qb", "upper", lower)
        self.propose("b")
        upper = self.env["HEAD_ID"]
        self.git("checkout", "-q", "main")
        self.ordered_retry(lower, upper)

    def test_checker_exit_zero_cannot_end_a_stack_successfully(self):
        import stack
        driver = self.repo / "tools/whole-way.py"
        driver.write_text("raise SystemExit(0)\n")
        with self.assertRaisesRegex(SystemExit, "exited while loading"):
            stack.integration_ranges("unused", ["a", "b"], [], self.repo)

    def test_tip_lands_two_steps(self):
        lower, upper = self.tip_fixture([(1, "true # lower"), (2, "true # upper")])
        self.git("branch", "-f", "candidate", lower)
        self.git("branch", "upper", upper)
        self.ordered_retry(lower, upper, groups=26)

    def test_same_destination_pair_shares_integration_after_interruption(self):
        lower, upper = self.integration_heads(2)
        self.git("branch", "-f", "candidate", lower)
        self.git("branch", "upper", upper)
        self.git("config", "standards.issues", "fixture/issues")
        self.ordered_retry(lower, upper, shared=True)

    def test_incompatible_pair_recovers_after_first_squash(self):
        lower, upper = self.integration_heads(2, checker=0)
        self.git("branch", "-f", "candidate", lower)
        self.git("branch", "upper", upper)
        self.git("config", "standards.issues", "fixture/issues")
        self.ordered_retry(lower, upper, interrupted=True)

    def ordered_retry(self, lower, upper, groups=0, shared=False, interrupted=False):
        self.git("config", "standards.issues", "fixture/issues")
        second = self.result.with_name("second")
        second.write_text("second")
        # Task definitions remain fixed when a publication report changes.
        first_task, next_task = self.repo.parent / "task1", self.repo.parent / "task2"
        first_task.write_text("lower task")
        next_task.write_text("upper task")
        self.record_comparison("main", lower, first_task)
        self.record_comparison(lower, upper, next_task)
        remote = self.repo.parent / "remote.git"
        self.git("clone", "-q", "--bare", ".", str(remote))
        self.env["URL"] = str(remote)
        # Model only the expected update inside the disposable fixture.
        git = self.repo.parent / "git"
        git.write_text(f"""#!/bin/sh
set -eu
real="{shutil.which('git')}"
if test "$1" = push; then
    test "$2" = "$URL" && test "$#" = 3 || exit 2
    case "$3" in *:refs/heads/upper) ;; *) exit 2;; esac
    exec "$real" --git-dir="$URL" fetch -q "$PWD" "$3"
fi
exec "$real" "$@"
""")
        git.chmod(0o700)
        (self.repo.parent / "gh").write_text(r"""#!/bin/sh
set -eu
remote() { git --git-dir="$URL" "$@"; }
case "$*" in
  "issue view 1 --repo fixture/issues --json state -q .state") echo OPEN; exit;;
  "repo view --json url"*) echo "$URL"; exit;;
  "repo view --json nameWithOwner"*) echo fixture/repo; exit;;
  "api repos/fixture/repo/stacks"*) echo '[]'; exit;;
  "api "*/reviews*) echo '[[]]'; exit;;
  "api "*) n=${2##*/};;
  *) n=$3;;
esac
case "$n" in
  1) branch=candidate;;
  2) branch=upper;;
  *) exit 2;;
esac
head=$(remote rev-parse "$branch")
base=$(remote rev-parse main)
case "$*" in
  *" --json baseRefName "*) echo main;;
  *" --json headRefOid,baseRefName "*) printf '%s\tmain\n' "$head";;
  *" --json headRefOid,headRefName,"*) echo "$head $branch main";;
  *" --json mergeCommit "*) echo "$base";;
  *" --json state,"*) echo '{"state":"MERGED","headRefOid":"'"$head"'","baseRefName":"main","mergeCommit":{"oid":"'"$base"'"}}';;
  *" --json headRefName,"*) echo '{"state":"OPEN","headRefOid":"'"$head"'","headRefName":"'"$branch"'","baseRefName":"main","isDraft":false,"isCrossRepository":false,"statusCheckRollup":[],"reviewDecision":"","latestReviews":[]}';;
  "api "*) echo '{"number":'"$n"',"head":{"sha":"'"$head"'","ref":"'"$branch"'"},"base":{"ref":"main","sha":"'"$base"'"},"state":"open","draft":false,"merged":false}';;
  "pr merge "*)
    echo "publish $n" >>"$LOG"
    if test -f "$LOG.pause"; then
      echo changed >"$CHANGE_REPORT"
      exit 1
    fi
    commit=$(remote commit-tree "$head^{tree}" -p "$base" -m squash)
    remote update-ref refs/heads/main "$commit"
    if test -f "$LOG.after" && test "$n" = 1; then exit 1; fi;;
  *) exit 2;;
esac
""")
        command = ("bash", "tools/merge.sh", "--stack", "1", lower, "1", str(self.result),
                   "2", upper, "2", str(second))
        pause = self.log.with_suffix(".pause")
        pause.touch()
        self.env["CHANGE_REPORT"] = str(second)
        first_attempt = self.invoke(*command, succeeds=False)
        def events():
            return [line for line in self.log.read_text().splitlines()[groups:]
                    if not line.startswith(("scenario ", "mutation ", "report ", "candidate "))]
        gates = ["gate"] if shared else ["gate", "gate"]
        self.assertEqual(events(), gates + ["publish 1"], first_attempt)
        if interrupted and not shared:
            import runpy
            expected = runpy.run_path(self.env["REAL_CHECK"])["WAYS"]
            self.assertCountEqual([row.removeprefix("candidate ") for row in self.log.read_text().splitlines()
                                   if row.startswith("candidate ")], ["files", *expected])
        pause.unlink()
        saved, = (self.repo / ".git").glob("ordered-results-*")
        self.assertEqual(second.read_text().strip(), "changed")
        self.assertEqual((saved / "second.md").read_text(), "second")
        if shared or interrupted:
            after = self.log.with_suffix(".after")
            after.touch()
            self.invoke(*command[:-1], str(saved / "second.md"), succeeds=False)
            self.assertEqual(self.git("--git-dir=" + str(remote), "rev-parse", "main^{tree}"),
                             self.git("rev-parse", lower + "^{tree}"))
            after.unlink()
            record = self.repo / ".git/unseen/codex" / self.git("rev-parse", upper + "^{tree}")
            proof = record.read_bytes()
            record.unlink()
            rejection = self.invoke(*command[:-1], str(saved / "second.md"), succeeds=False)
            self.assertIn("missing or incomplete independent comparison", rejection)
            self.assertNotIn("publish 2", events())
            record.write_bytes(proof)
        self.invoke(*command[:-1], str(saved / "second.md"))
        self.assertEqual(events(), gates + ["publish 1", "publish 1", "closed", "publish 2", "closed"])
        if shared:
            self.assert_jobs(1)
        self.assertEqual(self.git("--git-dir=" + str(remote), "rev-parse", "main^{tree}"),
                         self.git("rev-parse", upper + "^{tree}"))

    def test_two_early_requests_share_only_a_finished_success(self):
        early = ("bash", "tools/merge.sh", "--check-merge", self.env["HEAD_ID"], str(self.result))
        failure = self.log.with_suffix(".fail")
        failure.touch()
        self.invoke(*early, succeeds=False)
        failure.unlink()
        with concurrent.futures.ThreadPoolExecutor(2) as pool:
            jobs = [pool.submit(self.invoke, *early) for _ in range(2)]
            for job in jobs:
                job.result()
        self.invoke(*self.merge)
        self.assertEqual(self.log.read_text().splitlines(), ["gate", "gate", "publish", "closed"])
        receipt, = [f for f in (self.repo / ".git/stack-gates").iterdir() if not f.suffix]
        receipt.write_bytes(b"partial")
        self.invoke(*early)
        changed = self.repo / "tools/whole-way.py"
        changed.write_text(changed.read_text() + "# revised check")
        self.invoke(*early, succeeds=False)
        self.commit("checker")
        self.invoke(*early)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 4)

    def test_closure_uses_the_checked_report(self):
        self.env["CHANGE_REPORT"] = str(self.result)
        self.invoke(*self.merge)
        self.assertEqual(self.result.read_text().strip(), "changed")
        self.assertEqual(self.log.with_suffix(".closed").read_text(), "first")

    def test_closure_failure_keeps_the_checked_report(self):
        self.log.with_suffix(".reject").touch()
        self.env["CHANGE_REPORT"] = str(self.result)
        self.invoke(*self.merge, succeeds=False)
        saved, = (self.repo / ".git").glob("result-1.*")
        self.assertEqual(saved.read_text(), "first")

    def test_implicit_client_and_expected_base(self):
        self.env.pop("EVAL_PROVIDER", None)
        self.env.pop("CODEX_THREAD_ID", None)
        early = ("bash", "tools/merge.sh", "--check-merge", self.env["HEAD_ID"], str(self.result))
        self.invoke(*early)
        self.env["CODEX_THREAD_ID"] = "one"
        self.invoke(*early)
        self.env["CODEX_THREAD_ID"] = "two"
        self.invoke(*early)
        self.assertEqual(self.log.read_text().splitlines(), ["gate", "gate"])
        self.invoke("python3", "-B", "tools/stack.py", "--gate", *early[-2:],
                    self.env["HEAD_ID"], succeeds=False)

    def test_failed_parent_promotes_a_retry_only_for_its_fix(self):
        task = self.repo.parent / "task"
        task.write_text("original")
        def check(fail=False):
            self.record_comparison("main", self.env["HEAD_ID"], task)
            self.env["TEST_RETRY"] = "fail" if fail else "check"
            self.invoke("python3", "-B", "tools/stack.py", "--gate",
                        self.env["HEAD_ID"], str(self.result), succeeds=not fail)

        check(fail=True)
        self.git("checkout", "-q", "candidate")
        self.propose("other")
        task.write_text("another task")
        self.git("checkout", "-q", "main")
        check()
        self.git("checkout", "-q", "candidate")
        self.propose("fix")
        task.write_text("original")
        self.git("checkout", "-q", "main")
        check()
        self.assertEqual(self.log.read_text().splitlines(), ["first,last", "first,last", "last,first"])

    def test_reused_local_branch_has_no_unrelated_retry(self):
        self.env["TEST_RETRY"] = "fail"
        self.invoke("bash", "tools/merge.sh", "--check-merge",
                    self.env["HEAD_ID"], str(self.result), succeeds=False)
        self.git("branch", "-m", "candidate", "old")
        self.git("checkout", "-qb", "candidate", "main")
        self.propose("other")
        self.git("checkout", "-q", "main")
        self.env["TEST_RETRY"] = "check"
        self.invoke("bash", "tools/merge.sh", "--check-merge", self.env["HEAD_ID"], str(self.result))
        self.assertEqual(self.log.read_text().splitlines(), ["first,last", "first,last"])

    def test_same_branch_direct_child_without_task_identity_starts_fresh(self):
        self.env["TEST_RETRY"] = "fail"
        self.invoke("bash", "tools/merge.sh", "--check-merge",
                    self.env["HEAD_ID"], str(self.result), succeeds=False)
        self.git("checkout", "-q", "candidate")
        self.propose("other")
        self.git("checkout", "-q", "main")
        self.env["TEST_RETRY"] = "check"
        self.invoke("bash", "tools/merge.sh", "--check-merge", self.env["HEAD_ID"], str(self.result))
        self.assertEqual(self.log.read_text().splitlines(), ["first,last", "first,last"])

    def test_pull_number_distinguishes_a_new_step_from_a_correction(self):
        def check(pr, fail=False):
            self.env["TEST_RETRY"] = "fail" if fail else "check"
            self.env["STACK_RETRY_PR"] = pr
            if fail:
                self.invoke("bash", "tools/merge.sh", "--check-merge",
                            self.env["HEAD_ID"], str(self.result), succeeds=False)
            else:
                self.invoke("python3", "-B", "tools/stack.py", "--gate",
                            self.env["HEAD_ID"], str(self.result), self.git("rev-parse", "main"))

        check("1", fail=True)
        self.git("checkout", "-qb", "second", "candidate")
        self.propose("step")
        self.git("checkout", "-q", "main")
        check("2")
        self.git("checkout", "-qb", "renamed", "main")
        self.propose("fix")
        self.git("checkout", "-q", "main")
        check("1")
        self.assertEqual(self.log.read_text().splitlines(), ["first,last", "first,last", "last,first"])

    def test_publication_retry_and_changed_inputs(self):
        pause = self.log.with_suffix(".pause")
        pause.touch()
        self.invoke(*self.merge, succeeds=False)
        pause.unlink()
        self.invoke(*self.merge)
        self.assertEqual(self.log.read_text().splitlines(), ["gate", "publish", "publish", "closed"])
        self.result.write_text("second")
        self.invoke(*self.merge)
        self.git("checkout", "-q", "candidate")
        self.propose("b")
        self.git("checkout", "-q", "main")
        self.invoke(*self.merge)
        self.assertEqual(self.log.read_text().splitlines().count("gate"), 3)

if __name__ == "__main__":
    unittest.main()
