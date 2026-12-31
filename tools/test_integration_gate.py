"""Integration receipts in a disposable repository with offline publication."""
import concurrent.futures
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


class SourcedAssertions(unittest.TestCase):
    def test_pipeline_branches_keep_order_within_each_process(self):
        import integration_gate as gate
        program = ["{", "first", "last", "} | consume", "consume() {", "read value",
                   "comm <(a) <(b) | while IFS= read -r line; do", "echo", "done | sort"]
        def replay(sequence):
            events = [(n, command) for n, command, _, _ in sequence]
            positions = [((b"script", fn, str(n).encode()), level) for n, _, fn, level in sequence]
            gate.pipeline_branches(events, positions, program)
            return events
        first, last = (2, b"first", b"produce", 2), (3, b"last", b"produce", 2)
        call = (4, b"consume", b"produce", 1)
        enter, read = (5, b"consume", b"consume", 2), (6, b"read value", b"consume", 2)
        expected = replay([call, first, last, enter, read])
        self.assertEqual(expected, replay([first, call, enter, last, read]))
        for variant in ([call, last, first, enter, read], [call, first, last, read],
                        [call, first, first, last, enter, read], [call, first, last, read, enter]):
            self.assertNotEqual(expected, replay(variant))
        comm = (7, b"comm <(a) <(b)", b"loop", 0)
        a, b = (7, b"a", b"loop", 0), (7, b"b", b"loop", 0)
        step, echo = (7, b"IFS= read -r line", b"loop", 1), (8, b"echo", b"loop", 1)
        sort = (9, b"sort", b"loop", 0)
        expected = replay([comm, a, b, step, echo, step, sort])
        self.assertEqual(expected, replay([comm, sort, step, b, a, echo, step]))
        self.assertNotEqual(expected, replay([comm, sort, step, b, a, step, echo]))

    def test_concurrent_filters_keep_each_call_and_the_producer_order(self):
        import integration_gate as gate
        assignment = b'out="$(produce | sort -u | cut -f2)"'
        sort, cut = b"sort -u", b"cut -f2"
        def replay(sequence, expression=assignment):
            events = [(1, expression)] + [(site, cmd) for site, _, cmd in sequence]
            positions = [(1, 0)] + [(site, depth) for site, depth, _ in sequence]
            return gate.concurrent_filters(events, positions)
        first, second = (2, 2, b"first"), (2, 2, b"second")
        a, b = (1, 1, sort), (1, 1, cut)
        expected = replay([a, b, first, second])
        self.assertEqual(replay([first, b, second, a]), expected)
        for sequence in ([first, second, a], [second, first, a, b], [first, second, a, b, b],
                         [first, second, a, (3, 1, cut)], [first, second, a, (1, 2, cut)],
                         [first, second, (1, 0, sort), b]):
            self.assertNotEqual(replay(sequence), expected)
        quoted = b'''out="$(echo 'x | sort -u | cut -f2')"'''
        self.assertNotEqual(replay([first, a], quoted), replay([a, first], quoted))

    def test_pipeline_start_keeps_every_read_and_the_producer_order(self):
        import integration_gate as gate
        pipeline = b'''items="$(set -o pipefail
  while [ "$i" -lt 3 ]; do
    produce "$i" || exit 1
    i=$((i + 1))
  done | while IFS= read -r row; do
    use "$row" || exit 1
  done)"'''
        start = [("a", pipeline), ("a", b"set -o pipefail")]
        writer = [("a", b'[ "$i" -lt 3 ]'), ("a", b'produce "$i"'), ("a", b"local count"),
                  ("a", b"shift 3"), ("a", b'for file in "$@"')]
        read = ("a", b"IFS= read -r row")
        tail = [("a", b'echo "$row"'), read]
        expected = start + [read] + writer + tail
        def replay(events):
            sites = {e: ((b"a", b"caller", str(n).encode()), d) for e, n, d in
                     [(start[0], 10, 0), (start[1], 10, 1), (writer[0], 11, 2),
                      (writer[1], 12, 2), (read, 14, 2), (tail[0], 15, 2)]}
            positions = [sites.get(e, ((b"a", b"produce", b"42"), 2)) for e in events]
            return gate.pipeline_starts(events.copy(), positions)
        for i in range(len(writer) + 1):
            events = start + writer[:i] + [read] + writer[i:] + tail
            self.assertEqual(replay(events), expected)
        for events in (start + writer + tail, start + [read] + writer[::-1] + tail,
                       start + writer + [("b", read[1])] + tail,
                       start + writer + tail + [read]):
            self.assertEqual(replay(events), events)
            self.assertNotEqual(events, expected)

    def test_issue_guard_rename_preserves_the_request_and_its_observation(self):
        import integration_gate as gate
        command = """guarded '{"command": "gh issue edit 7 -R org/CodingStandards-One --add-label low"}' actor"""
        check = 'holds "allowed" [ $? -eq 0 ]'
        before = command + "\n" + check
        after = before.replace("-One", "-Two")
        self.assertEqual(gate.guard_rename(before, after), ("One", "Two"))
        for old, new in (("actor", "other"), ("edit", "close"), ("org/", "new/"),
                         ("low", "high"), ("-Two", "-Two; true"), ("allowed", "ignored"),
                         ("$?", "0"), ("-eq 0", "-eq 1")):
            self.assertIsNone(gate.guard_rename(before, after.replace(old, new)))
        self.assertIsNone(gate.guard_rename(before + "\n" + before,
                                            after + "\n" + after.replace("Two", "More")))
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder).resolve()
            program = root / "copy/run-group"
            program.parent.mkdir()
            program.write_text('set -uo pipefail\nholds() {\n shift; "$@"\n}\n'
                               'guarded() { :; }\n' + after + '\n')
            sites, trace = root / "sites", root / "assertions"
            lines = gate.record_assertions(program)
            env = dict(os.environ, SITE_LOG=str(sites), ASSERTION_LOG=str(trace))
            subprocess.run(["bash", program], cwd=program.parent, env=env, check=True)
            original = [line.replace("-Two", "-One") for line in lines]
            verified = gate.verify_guard_calls(original, lines, sites, trace, root, ("One", "Two"))
            commands = gate.replay_commands(sites, lines)
            changed = command.replace("-One", "-Two").encode()
            self.assertIn(changed, commands)
            self.assertNotIn(command.encode(), commands)
            baseline = [command.encode() if cmd == changed else cmd for cmd in commands]
            self.assertTrue(gate.guard_comparison(baseline, commands, verified))
            self.assertFalse(gate.guard_comparison(baseline, commands[:-1], verified))
            self.assertFalse(gate.guard_comparison(baseline, commands + [changed], verified))
            self.assertFalse(gate.guard_comparison(baseline, commands, verified[:-1]))
            self.assertFalse(gate.guard_comparison(
                baseline, [b"new argument" if c == changed else c for c in commands], verified))
            trace.write_bytes(b"")
            with self.assertRaises(ValueError):
                gate.verify_guard_calls(original, lines, sites, trace, root, ("One", "Two"))

    def test_literal_output_and_branch_creation_do_not_hide_later_conditions(self):
        import integration_gate as gate
        for prefix in ("git switch -c feature", "  git switch -q -c task/42",
                       "else echo '[[]]'", "echo '[[ -f file ]]'"):
            self.assertFalse(gate.opaque_operands(prefix))
            for suffix in (" && python3 -c 'assert False'", "; [[ -f file ]]"):
                self.assertTrue(gate.opaque_operands(prefix + suffix))
        for command in ("eval '[[ -f file ]]'", "echo 'ok'$(sh -c test)", "bash -c true"):
            self.assertTrue(gate.opaque_operands(command))

    def test_disposable_history_keeps_parent_content_across_clock_changes(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            trace = Path(folder) / "assertions"
            def commit(tree, timestamp, parent=b"", author=b"Builder"):
                identity = author + b" <a@b> " + timestamp + b" +0000\n"
                raw = (b"tree " + tree + b"\n" + parent + b"author " + identity
                       + b"committer " + identity + b"\nfixture\n")
                oid = hashlib.sha1(b"commit %d\0" % len(raw) + raw).hexdigest()
                trace.with_name("assertions." + oid).write_bytes(raw)
                return oid.encode()

            def history(time, tree=b"a" * 40, author=b"Builder"):
                start = commit(tree, time, author=author)
                head = commit(b"b" * 40, time, b"parent " + start + b"\n")
                return gate.fixture_commit(trace, head)

            old = history(b"1700000000")
            self.assertEqual(old, history(b"1800000000"))
            self.assertNotEqual(old, history(b"1800000000", tree=b"c" * 40))
            self.assertNotEqual(old, history(b"1800000000", author=b"Other"))

    def test_only_the_review_run_name_can_vary_in_a_fixture_message(self):
        import integration_gate as gate
        with tempfile.TemporaryDirectory() as folder:
            trace = Path(folder) / "assertions"
            def observed(data, messages=None):
                oid = hashlib.sha1(b"commit %d\0" % len(data) + data).hexdigest()
                trace.with_name("assertions." + oid).write_bytes(data)
                return gate.fixture_commit(trace, oid.encode(), messages)

            first = b"tree abc\nparent def\n\nTask\nGates: build=pass\nReview-Runs: 1, last 20261231T234500-42\n"
            later = first.replace(b"234500-42", b"234501-43")
            messages = {}
            self.assertEqual(observed(first, messages), observed(later, messages))
            self.assertEqual(len(messages), 2)
            self.assertEqual(len(set(messages.values())), 1)
            text = first.split(b"\n\n")[1].rstrip(b"\n")
            self.assertIn(text, messages)
            self.assertNotIn(text.replace(b"pass", b"fail"), messages)
            self.assertNotIn(text.replace(b"42", b"99"), messages)
            for old, new in ((b"abc", b"123"), (b"def", b"456"), (b"pass", b"fail"),
                             (b"1, last", b"2, last"), (b"234501-43", b"other")):
                self.assertNotEqual(observed(first), observed(later.replace(old, new)))
            fake = "0" * 40
            trace.with_name("assertions." + fake).write_bytes(first)
            with self.assertRaises(ValueError):
                gate.fixture_commit(trace, fake.encode())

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
                sites.write_bytes(b"\0".join([os.fsencode(source), b"", f"{number}:0".encode(), b":", b""]))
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


class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        home = Path(tmp.name).resolve()
        repo = home / "repo"
        tools = repo / "tools"
        tools.mkdir(parents=True)
        self.repo, self.log, self.result = repo, home / "log", home / "result"
        self.result.write_text("first")
        self.env = dict(os.environ, STACK_RETRY_PR="", PATH=str(home) + os.pathsep + os.environ["PATH"],
                        LOG=str(self.log), URL=str(repo), GIT_CONFIG_GLOBAL=os.devnull,
                        CHECKER=str(Path(__file__).resolve().with_name("whole-way.py")))
        for file in ("merge.sh", "stack.py", "preflight.py", "integration_gate.py"):
            shutil.copy2(Path(__file__).with_name(file), tools)
        (tools / "whole-way.py").write_text("""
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
        script(repo / "templates/review/lib/standards-issue.sh", 'test ! -f "$LOG.reject" || exit 1; cat "$3" >"$LOG.closed"; echo closed >>"$LOG"')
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

    def test_land_across_restored_launcher(self):
        self.land_chain(linked=True, heads=self.changed_launcher_chain())

    def land_chain(self, linked, heads=None):
        heads = heads or self.tip_fixture([(i, f"true # change {i}") for i in range(4)], warm=True)
        self.git("config", "standards.issues", "fixture/issues")
        home = self.repo.parent
        remote = home / "remote.git"
        self.git("clone", "--bare", "-q", ".", str(remote))
        self.env["URL"] = str(remote)
        command = ["bash", "tools/merge.sh", "--stack"]
        base = self.git("rev-parse", "HEAD")
        for i, head in enumerate(heads, 1):
            report = home / f"step{i}"
            report.write_text(f"task {i}")
            self.record_comparison(base, head, report)
            command.extend([str(i), head, str(i), str(report)])
            base = head
        state = home / "state.json"
        state.write_text(json.dumps(dict(heads=heads, linked=linked, merged=[], base=self.git("rev-parse", "HEAD"))))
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
                          sha=base if i==start else heads[i-1]))
if args[0]=="repo":
    print(url if args[3]=="url" else "fixture/repo")
elif args[0]=="issue":
    print("CLOSED")
elif args[0]=="pr":
    i = int(args[2])-1
    row = pr(i)
    fields = args[4]
    if fields=="mergeCommit":
        print(merged[i])
    elif fields=="headRefOid,baseRefName" and "-q" in args:
        print(heads[i]+"\tmain")
    elif fields=="headRefOid,headRefName,baseRefName":
        print(heads[i], f"branch{i}", "main")
    else:
        print(json.dumps(dict(state="MERGED" if i<start else "OPEN", headRefOid=heads[i],
              baseRefName="main" if i<=start else row["base"]["ref"], headRefName=row["head"]["ref"],
              mergeCommit=dict(oid=merged[i]) if i<start else None, isDraft=False,
              isCrossRepository=False, statusCheckRollup=[])))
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
    print(json.dumps(dict(number=7, open=True, base=dict(ref="main"),
                          pull_requests=[pr(i) for i in range(start,len(heads))])))
elif args[1].endswith("/merge-async"):
    assert int(args[1].split("/")[-2])==start+1 and "sha="+heads[start] in args
    assert os.environ["STACK_UPPER"]==",".join(heads[start+1:])
    if not data.get("interrupted"):
        data["interrupted"] = True
        state.write_text(json.dumps(data))
        sys.exit(1)
    parent = git("commit-tree", heads[start]+"^{tree}", "-p", base, "-m", "squash")
    merged.append(parent)
    git("push", "-q", url, parent+":refs/heads/main")
    for j in range(start+1,len(heads)):
        parent = git("commit-tree", heads[j]+"^{tree}", "-p", parent, "-m", "rewrite")
        heads[j] = parent
        git("push", "-q", url, parent+f":refs/heads/update{start}-{j}")
    state.write_text(json.dumps(data))
    print('{"status":"merged"}')
else:
    i = int(args[1].split("/")[-1])-1
    row = pr(i)
    if i<start:
        row.update(merged=True, state="closed", base=dict(ref="main",sha=merged[i-1] if i else data["base"]))
    print(json.dumps(row))
""")
        self.invoke(*command, succeeds=False)
        interrupted = json.loads(state.read_text())
        self.assertTrue(interrupted["linked"])
        self.assertTrue(interrupted["interrupted"])
        self.assertEqual(interrupted["merged"], [])
        self.invoke(*command)
        self.invoke(*command)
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
                                   isDraft=False, isCrossRepository=False, statusCheckRollup=[]))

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

    def test_tip_lands_two_steps(self):
        lower, upper = self.tip_fixture([(1, "true # lower"), (2, "true # upper")])
        self.git("branch", "-f", "candidate", lower)
        self.git("branch", "upper", upper)
        self.ordered_retry(lower, upper, groups=26)

    def ordered_retry(self, lower, upper, groups=0):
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
        (self.repo.parent / "gh").write_text(r"""#!/bin/sh
set -eu
remote() { git --git-dir="$URL" "$@"; }
case "$*" in
  "repo view --json url"*) echo "$URL"; exit;;
  "repo view --json nameWithOwner"*) echo fixture/repo; exit;;
  "api repos/fixture/repo/stacks"*) echo '[]'; exit;;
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
  *" --json headRefName,"*) echo '{"state":"OPEN","headRefOid":"'"$head"'","headRefName":"'"$branch"'","baseRefName":"main","isDraft":false,"isCrossRepository":false,"statusCheckRollup":[]}';;
  "api "*) echo '{"number":'"$n"',"head":{"sha":"'"$head"'"},"base":{"ref":"main","sha":"'"$base"'"},"state":"open","draft":false,"merged":false}';;
  "pr merge "*)
    echo "publish $n" >>"$LOG"
    if test -f "$LOG.pause"; then
      echo changed >"$CHANGE_REPORT"
      exit 1
    fi
    commit=$(git commit-tree "$head^{tree}" -p "$base" -m squash)
    git push -q "$URL" "$commit:refs/heads/main";;
  *) exit 2;;
esac
""")
        command = ("bash", "tools/merge.sh", "--stack", "1", lower, "1", str(self.result),
                   "2", upper, "2", str(second))
        pause = self.log.with_suffix(".pause")
        pause.touch()
        self.env["CHANGE_REPORT"] = str(second)
        self.invoke(*command, succeeds=False)
        self.assertEqual(self.log.read_text().splitlines()[groups:], ["gate", "gate", "publish 1"])
        pause.unlink()
        saved, = (self.repo / ".git").glob("ordered-results-*")
        self.assertEqual(second.read_text().strip(), "changed")
        self.assertEqual((saved / "second.md").read_text(), "second")
        self.invoke(*command[:-1], str(saved / "second.md"))
        self.assertEqual(self.log.read_text().splitlines()[groups:],
                         ["gate", "gate", "publish 1", "publish 1", "closed", "publish 2", "closed"])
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
