"""Exercise selection and real group processes in a disposable self-test cache."""
from contextlib import nullcontext
from pathlib import Path
from itertools import product
import heapq
import random
import runpy
import statistics
import subprocess
import fcntl
import tempfile
import threading
import unittest
from unittest.mock import patch

runner = runpy.run_path(str(Path(__file__).resolve().parents[1] /
                            "templates/review/lib/selftest_groups.py"))


class Schedule(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cache = Path(tmp.name)
        self.acquire = lambda _: nullcontext(True)

    def test_negative_predicate_rejects_missing_input(self):
        fixtures = runner["pieces"]()[1]["fixtures"]
        body = fixtures[fixtures.index("no_match() {"):].split("\n}", 1)[0] + "\n}\n"
        path = self.cache / "input"
        for text, status in ((None, 1), ("ok", 0), ("forbidden", 1)):
            if text is not None:
                path.write_text(text)
            result = subprocess.run(["bash", "-pc", body + 'no_match -qF forbidden "$1"',
                                     "bash", str(path)], capture_output=True, timeout=5)
            self.assertEqual(result.returncode, status)

    def test_negative_search_requires_a_readable_log(self):
        fixtures = runner["pieces"]()[1]["fixtures"]
        body = fixtures[fixtures.index("never_says() {"):].split("\n}", 1)[0] + "\n}\n"
        script = ('FAILURES=0\nassertion_passed() { echo passed; }\n' + body +
                  'never_says trial forbidden "$1"\nexit "$FAILURES"')
        path = self.cache / "log"
        for text, status in ((None, 1), ("ok", 0), ("forbidden", 1)):
            if text is not None:
                path.write_text(text)
            result = subprocess.run(["bash", "-pc", script, "bash", str(path)],
                                    capture_output=True, text=True, timeout=5)
            self.assertEqual(result.returncode, status)
            self.assertEqual("passed" in result.stdout.splitlines(), status == 0)

    def test_parser_timeout_cannot_be_cached_as_a_syntax_verdict(self):
        parse = runner["selftest_context"].complete_fragment
        command = "echo timeout-control"
        for error in (subprocess.TimeoutExpired("bash", 5), OSError("no parser")):
            parse.cache_clear()
            with patch.object(subprocess, "run", side_effect=error):
                with self.assertRaisesRegex(ValueError, "cannot determine shell boundary"):
                    parse(command)
            self.assertTrue(parse(command))

    def test_uncertain_group_runs_without_granting_a_pass(self):
        for command in ('for n in {1..3}; do\n  holds "$n" true\ndone',
                        'fn=holds\n"$fn" A true', 'fn=holds\n"$fn" A false'):
            with self.subTest(command=command), tempfile.TemporaryDirectory() as work:
                def prepare(group, root):
                    root.mkdir()
                    script = ('WORK="$1"\nholds() {\n  echo "$1" >>"$WORK/calls"\n  "$2"\n}\n'
                              + command + '\nexit_code=$?\necho passed >"$WORK/finished"\nexit "$exit_code"\n')
                    (root / "run-group").write_text(script)
                    return "launcher"
                with patch.dict(runner["run"].__globals__, prepare=prepare, fingerprint=lambda *_: "key"):
                    result = runner["run"]("dynamic", Path(work), self.cache, "", self.acquire)
                self.assertFalse(result)
                self.assertFalse((self.cache / "dynamic-key").exists())
                calls = (Path(work) / "dynamic-work/calls").read_text().splitlines()
                self.assertEqual(calls, ["1", "2", "3"] if command.startswith("for") else ["A"])

    def test_unreached_assertion_cannot_publish_or_cache_a_pass(self):
        fixtures = runner["pieces"]()[1]["fixtures"]
        checks = fixtures[fixtures.index("assertion_passed() {"):fixtures.index("# The newest review")]
        checks += fixtures[fixtures.index("holds() {"):].split("\n}", 1)[0] + "\n}\n"
        for guard in ("true", "false"):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as work:
                def prepare(group, root):
                    root.mkdir()
                    body = ('WORK="$1"\nFAILURES=0\n' + checks +
                            'holds "repeated" true\nif ' + guard + '; then\n'
                            '  holds "repeated" \\\n    true\nfi\n'
                            'echo passed >"$WORK/finished"\n')
                    (root / "run-group").write_text(body)
                    return "launcher"
                with patch.dict(runner["run"].__globals__, prepare=prepare, fingerprint=lambda *_: "key"):
                    result = runner["run"](guard, Path(work), self.cache, "", self.acquire)
                self.assertEqual(result, guard == "true")
                self.assertEqual((self.cache / (guard + "-key")).exists(), guard == "true")

    def test_sibling_success_cannot_cover_a_skipped_assertion(self):
        fixtures = runner["pieces"]()[1]["fixtures"]
        checks = fixtures[fixtures.index("assertion_passed() {"):fixtures.index("# The newest review")]
        checks += fixtures[fixtures.index("holds() {"):].split("\n}", 1)[0] + "\n}\n"
        for guard in ("true", "false"):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as work:
                def prepare(group, root):
                    root.mkdir()
                    script = 'WORK="$1"\nFAILURES=0\n' + checks + """
nested() {
  holds "same" true
  if "$1"; then
    holds "same" true
  fi
}
wrapper() {
  nested "$1"
}
wrapper true
wrapper """ + guard + '\necho passed >"$WORK/finished"\n'
                    (root / "run-group").write_text(script)
                    return "launcher"
                with patch.dict(runner["run"].__globals__, prepare=prepare, fingerprint=lambda *_: "key"):
                    result = runner["run"](guard, Path(work), self.cache, "", self.acquire)
                self.assertEqual(result, guard == "true")
                self.assertEqual((self.cache / (guard + "-key")).exists(), guard == "true")

    def test_separate_compound_commands_are_not_alternatives(self):
        script = """wrapper() {
  if true; then
    check first
  :; fi
  :; if true; then :
  else
    check second
  fi
}
wrapper
"""
        required = list(runner["assertion_sites"](script, paths=True))
        (self.cache / "assertions").write_text("3:10:0\n")
        self.assertEqual(runner["missing_assertions"](required, self.cache), [[(10, 7)]])

    def test_alternative_checks_still_require_the_following_sibling(self):
        script = """wrapper() {
  if condition; then
    check "left"
  else
    prepare
    holds "right"
  fi
  says "detail"
}
wrapper "first"
wrapper "second"
"""
        required = list(runner["assertion_sites"](script, paths=True))
        log = self.cache / "assertions"
        log.write_text("3:10:0\n8:10:0\n6:11:0\n8:11:0\n")
        self.assertEqual(runner["missing_assertions"](required, self.cache), [])
        log.write_text("3:10:0\n8:10:0\n6:11:0\n8:10:0\n")
        self.assertEqual(runner["missing_assertions"](required, self.cache), [[(11, 8)]])

    def test_nested_loop_counts_multiply_per_call_without_leaking_to_siblings(self):
        script = """repeat() {
  for first in one two; do
    for second in a b c; do
      check "$first $second"
    done
  done
  holds "after" true
}
for outer in first second; do
  repeat
done
check "outside"
"""
        required = list(runner["assertion_sites"](script, paths=True))
        self.assertEqual(len(required), 15)
        log = self.cache / "assertions"
        log.write_text("4:10:0\n" * 11 + "7:10:0\n" * 2 + "12:0\n")
        self.assertEqual(runner["missing_assertions"](required, self.cache), [[(10, 4)]])
        with log.open("a") as out:
            print("4:10:0", file=out)
        self.assertEqual(runner["missing_assertions"](required, self.cache), [])

    def test_assignment_prefix_keeps_its_own_check(self):
        script = """wrapped() {
  check "$1"
}
MODE=one NOTE="two words" wrapped "this one"
MODE=two wrapped "this one"
"""
        self.assertEqual(list(runner["assertion_sites"](script)), [4, 5])
        expected = list(runner["assertion_sites"](script, paths=True))
        (self.cache / "assertions").write_text("2:4:0\n")
        self.assertEqual(runner["missing_assertions"](expected, self.cache), [[(5, 2)]])

    def test_unresolved_assertion_sites_fail_closed(self):
        for program in ('false && holds skipped true', 'wrap() {\n  false || holds skipped false\n}\nwrap',
                        'for n in {1..3}; do\n  holds "$n" true\ndone',
                        'for n in "$@"; do\n  holds "$n" true\ndone',
                        'for n in *.txt; do\n  holds "$n" true\ndone'):
            with self.subTest(program=program), self.assertRaises(ValueError):
                list(runner["assertion_sites"](program, paths=True))

    def test_separate_do_and_short_circuit_assignment(self):
        for program in ('false && MODE=x holds skipped true',
                        'for x in a b\ndo\n  holds "$x" true\ndone',
                        'for x in a b\n do\n  MODE=y holds "$x" true\ndone'):
            with self.subTest(program=program), self.assertRaises(ValueError):
                list(runner["assertion_sites"](program, paths=True))

    def test_loop_headers_and_terminators_preserve_scope(self):
        for header in ("for n in 0 05; do # trials", "for\tn  in 0 05 ;do  # inputs",
                       "for n in '0 # zero' 05; do"):
            script = header + '\n  holds item true\n done # end\nholds after true\n'
            with self.subTest(header=header):
                required = list(runner["assertion_sites"](script, paths=True))
                self.assertEqual(len(required), 3)
                (self.cache / "assertions").write_text("2\n4\n")
                self.assertEqual(runner["missing_assertions"](required, self.cache), [[(2,)]])

    def test_unproven_loop_delimiters_cannot_authorize_one_iteration(self):
        for header in ("for x in a b; {", "for x in a b\n{", "for x\nin a b; {",
                       "for x in a b; # input\n{", "for x in a b; { :",
                       "for ((i=0;i<2;i++)); {", "select x in a b; {"):
            script = "holds first true\n" + header + "\n  holds item true\n}\n"
            for paths in (False, True):
                with self.subTest(header=header, paths=paths), self.assertRaises(ValueError):
                    list(runner["assertion_sites"](script, paths=paths))

    def test_loops_with_unknown_counts_cannot_prove_coverage(self):
        for header in ("for n; do", "for ((i=0;i<2;i++)); do", "while next; do",
                       "for x in a b\n # detail\n do # start", "until complete; do"):
            with self.subTest(header=header), self.assertRaises(ValueError):
                list(runner["assertion_sites"](header + "\n  holds item true\ndone", paths=True))

    def test_unmatched_body_opener_never_defaults_to_one_execution(self):
        for header in ("while\n  next; do", "until\n  complete\ndo",
                       "while first &&\n second\n # comment\n do",
                       "while\n read item\n do :",
                       "select n\nin a b; do"):
            with self.subTest(header=header), self.assertRaises(ValueError):
                list(runner["assertion_sites"](header + "\n  holds item true\ndone", paths=True))

    def test_continued_compact_function_cannot_hide_following_checks(self):
        script = 'valid() { test -s "$1" ' + chr(92) + '\n  >/dev/null; }\nholds valid valid data\n'
        self.assertEqual(list(runner["assertion_sites"](script)), [3])
        self.assertEqual(list(runner["assertion_sites"](script, paths=True)), [frozenset({(3,)})])

    def test_printed_success_requires_a_receipt_outside_the_sink(self):
        source = 'assertion_passed() {\n  echo "ok    $1"\n}\n'
        self.assertEqual(list(runner["assertion_sites"](source, paths=True)), [])
        with self.assertRaises(ValueError):
            list(runner["assertion_sites"](source + 'echo "ok    escaped"\n', paths=True))

    def test_inline_assertion_cannot_disappear_in_a_skipped_wrapper(self):
        for body in ("holds skipped true", "FLAG=x holds skipped true", "check skipped 1"):
            script = "wrapper() { " + body + "; }\nif false; then\n  wrapper\nfi\n"
            with self.subTest(body=body), self.assertRaises(ValueError):
                list(runner["assertion_sites"](script, paths=True))

    def test_pipeline_prefixes_cannot_hide_a_skipped_assertion(self):
        for prefix in ("time", "time -p", "!", "time !", "! time -p", "time MODE=x"):
            script = 'holds first true\nif false; then\n  ' + prefix + ' holds skipped true\nfi\n'
            with self.subTest(prefix=prefix):
                required = list(runner["assertion_sites"](script, paths=True))
                (self.cache / "assertions").write_text("1\n")
                self.assertEqual(runner["missing_assertions"](required, self.cache), [[(3,)]])

    def test_uncertain_assignment_boundaries_cannot_hide_calls(self):
        for prefix in ("MODE=$(echo one)", "A=x MODE=$(printf '%s %s' a b)",
                       "time MODE=$(echo $(echo one))", "MODE=`echo one`"):
            script = 'holds first true\nif false; then\n  ' + prefix + ' holds skipped true\nfi\n'
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                list(runner["assertion_sites"](script, paths=True))

    def test_ambiguous_redirects_never_waive_unexecuted_checks(self):
        for prefix in ("> /dev/null", "2>log", "3<&0", "&>file", "MODE=x <input",
                       'time >"a b"', "false && >log", "if >log", "{fd}>log"):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    f"holds first true\nif false; then\n {prefix} holds skipped true\nfi", paths=True))

    def test_separators_between_arguments_with_mixed_quotes(self):
        for arg in ('"$x it\'s"', '"it\'s $x"', '"$x ' + chr(92) + '" it\'s"', '"$(echo x) it\'s"'):
            with self.subTest(arg=arg), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    f"holds first true\nif false; then\n echo {arg}; holds skipped true; echo {arg}\nfi",
                    paths=True))
        for arg in ('"$x; holds data"', "'; holds data'", '"$(echo x); holds data"'):
            self.assertEqual(len(list(runner["assertion_sites"](
                f"holds first true\necho {arg}", paths=True))), 1)

    def test_shell_quotes_can_span_lines_around_an_unexecuted_check(self):
        for quote in ("'", '"'):
            for first in ("text", "# text", ""):
                source = (f"holds first true\nif false; then\n echo {quote}a\n"
                          f"{first}{quote}; holds second true; echo {quote}b\nc{quote}\nfi")
                with self.subTest(quote=quote, first=first), self.assertRaises(ValueError):
                    list(runner["assertion_sites"](source, paths=True))
            data = f"holds first true\necho {quote}a\ntext; holds data; end\nb{quote}\n"
            self.assertEqual(len(list(runner["assertion_sites"](data, paths=True))), 1)

    def test_literal_quoting_does_not_hide_command_names(self):
        for name in ("'holds'", '"holds"', 'ho"ld"s', r'\holds', r'ho\lds', 'MODE+=x holds'):
            with self.subTest(name=name):
                self.assertEqual(len(list(runner["assertion_sites"](
                    f"holds first true\nif false; then\n {name} skipped true\nfi", paths=True))), 2)

    def test_assertion_names_split_across_physical_lines_are_rejected(self):
        with self.assertRaises(ValueError):
            list(runner["assertion_sites"](
                "holds first true\nif false; then\n ho" + chr(92) + "\nlds skipped true\nfi",
                paths=True))

    def test_indirect_assertions_cannot_borrow_a_neighbours_success(self):
        for name in ('check', '"holds"', r'\holds'):
            with self.subTest(name=name), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    f'holds first true\nverify={name}\nfalse && "$verify" skipped\nholds final true',
                    paths=True))

    def test_compound_lists_cannot_hide_calls_after_control_words(self):
        for context in ("if false; then {}; fi", "if true; then :; else {}; fi",
                        "if true; then :; elif {}; then :; fi",
                        "while false; do {}; done", "until true; do {}; done",
                        "case x in y) {} ;; esac", "false && ( {} )",
                        "false && {{ {}; }}", "if false; then if {}; then :; fi; fi",
                        "false && echo $({})", "false && echo `{}`"):
            for call in ("holds", r"\holds", "time MODE=x holds", ">out holds", "'holds'"):
                program = "holds first true\n" + context.format(call + " skipped true")
                with self.subTest(program=program), self.assertRaises(ValueError):
                    list(runner["assertion_sites"](program, paths=True))

    def test_array_words_cannot_close_a_loop(self):
        for assignment in ("items=(done)", "items+=(done value)", "items=(done do)",
                           "items=(\ndone\n)", "items=(do value)"):
            program = ("for n in a b; do\n" + assignment +
                       "\n  [[ $n == b ]] && continue\n  holds item true\ndone\n")
            with self.subTest(assignment=assignment):
                ran = subprocess.run(["bash", "-pc", "holds(){ echo hit; }\n" + program],
                                     text=True, capture_output=True, check=True)
                self.assertEqual(ran.stdout, "hit\n")
                required = list(runner["assertion_sites"](program, paths=True))
                self.assertEqual(len(required), 2)

    def test_ambiguous_closing_words_never_reduce_loop_coverage(self):
        for expression in ("case x in x|done) :;; esac", "[[ ( done ) ]]", "echo { done }"):
            script = "for n in a b; do\n" + expression + "\n  holds item true\ndone\n"
            with self.subTest(expression=expression):
                subprocess.run(["bash", "-np"], input=script, text=True, check=True)
                with self.assertRaisesRegex(ValueError, "ambiguous loop keyword"):
                    list(runner["assertion_sites"](script, paths=True))

    def test_balanced_data_cannot_disguise_a_missing_iteration(self):
        for template in ("[[ ( {} ) ]]", "echo {{ {} }}", "case x in x|{}) :;; esac"):
            script = ("for n in a b; do\n" + template.format("done") +
                      "\n  [[ $n == b ]] && continue\n  holds item true\n" +
                      template.format("do") + "\ndone\n")
            with self.subTest(template=template):
                subprocess.run(["bash", "-np"], input=script, text=True, check=True)
                with self.assertRaisesRegex(ValueError, "ambiguous loop keyword"):
                    list(runner["assertion_sites"](script, paths=True))

    def test_multiline_data_must_not_close_the_enclosing_loop(self):
        for expression in ("echo $((\n{}\n))", "((\n{}\n))", "echo $((1 +\n{}\n))"):
            script = ("for n in a b; do\n" + expression.format("done") +
                      "\n  [[ $n == b ]] && continue\n  holds item true\n" +
                      expression.format("do") + "\ndone\n")
            with self.subTest(expression=expression):
                ran = subprocess.run(["bash", "-pc", "holds(){ echo hit; }\n" + script],
                                     text=True, capture_output=True, check=True, timeout=5)
                self.assertEqual(ran.stdout.splitlines().count("hit"), 1)
                with self.assertRaisesRegex(ValueError, "unproven loop end"):
                    list(runner["assertion_sites"](script, paths=True))

    def test_quoted_loop_keywords_are_commands_not_boundaries(self):
        for command in ('"done"', "'done'", 'd"on"e', r'do\ne'):
            program = ('function done { :; }\nfor n in a b; do :; ' + command +
                       '\n  holds item true\ndone\n')
            with self.subTest(command=command):
                subprocess.run(["bash", "-np"], input=program, text=True, check=True)
                for paths in (True, False):
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](program, paths=paths))

    def test_last_check_keeps_its_inputs_before_inline_terminator(self):
        for suffix in ("; done", "\ndone"):
            program = "for n in a b; do\n  holds item true" + suffix
            iterations = {}
            required = list(runner["assertion_sites"](program, paths=True, iterations=iterations))
            self.assertEqual(len(required), 2)
            self.assertEqual(iterations[2], [(("n", "a"),), (("n", "b"),)])

    def test_partial_loop_bodies_never_reduce_the_required_count(self):
        for header in ("for n in a b; do :", "for n in a b; do : # ; done",
                       'for n in a b; do echo "; done"',  "for n in a b\ndo echo begin",
                       "while read n; do :", "until false; do echo begin"):
            with self.subTest(header=header), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    header + '\n if test "$n" = a; then\n  holds item true\n fi\ndone',
                    paths=True))

    def test_nested_loop_headers_retain_each_input_after_control_words(self):
        for start, end in (("if true; then ", "fi"), ("case a in a) ", ";; esac"),
                           ("true && ", ""), ("wrap() { ", "}\nwrap"), ("{ ", "}")):
            program = (start + 'for n in a b; do\n if test "$n" = a; then\n'
                       '  holds item true\n fi\ndone\n' + end)
            with self.subTest(start=start):
                required = list(runner["assertion_sites"](program, paths=True, iterations={}))
                self.assertEqual(len(required), 2)
                frames = "3:7" if "wrap" in start else "3"
                (self.cache / "assertions").write_text(f"{frames}\ta\n" * 2)
                self.assertEqual(len(runner["missing_assertions"](required, self.cache)), 1)
                (self.cache / "assertions").write_text(f"{frames}\ta\n{frames}\tb\n")
                self.assertFalse(runner["missing_assertions"](required, self.cache))

    def test_bash_calls_require_a_receipt_or_explicit_rejection(self):
        import itertools
        import subprocess
        names = ('holds', '"holds"', r'\holds', "'ho'lds", 'ho""lds', r"ho\lds",
                 "$'holds'", '$"holds"', 'ho' + chr(92) + '\nlds')
        names += ('"${unset_test_fn:-holds}"', '${unset_test_fn-holds}', 'h${unset_test_fn:-olds}',
                  '$(printf holds)', '"$(echo holds)"', 'eval holds', "h$'olds'")
        prefixes = ('', 'A=a#b ', 'A=# ', 'A="a # b" ', 'A=#x B=y ', 'A+=x ', r'MODE=\# ',
                    'MODE=1 > /dev/null ', '2>/dev/null ', 'time ', '! ', 'A="$(echo hi)" ',
                    r'A=x\ y ', 'A=1; ', 'A=x\t', 'A[0]=q ', 'A=(x y) ', 'A=1 B=2 ', 'A=$(true) ')
        forms = ('{}', 'if true; then {}; fi', 'true && {}', '{{ {}; }}', '( {} )',
                 'case x in x) {} ;; esac')
        sites = list(itertools.product(names, prefixes, forms))
        source = ['exec 3>&1', 'holds() { echo "$1" >&3; }']
        for index, (name, prefix, form) in enumerate(sites):
            source.append(form.format(f"{prefix}{name} {index}"))
        observed = subprocess.run(['bash', '-p'], input='\n'.join(source)+'\n',
                                  capture_output=True, timeout=15, text=True, check=True)
        reached = {int(line) for line in observed.stdout.splitlines()}
        self.assertIn(sites.index(('holds', 'A=a#b ', '{}')), reached)
        self.assertEqual({sites[i][0] for i in reached}, set(names))
        for index in reached:
            name, prefix, form = sites[index]
            with self.subTest(name=name, prefix=prefix, form=form):
                body = form.format(prefix + name + ' second true')
                script = 'holds first true\nif false; then\n' + body + '\nfi'
                try:
                    required = list(runner["assertion_sites"](script, paths=True))
                except ValueError:
                    continue
                (self.cache / "assertions").write_text("1\n")
                self.assertTrue(runner["missing_assertions"](required, self.cache))

    def test_aliases_can_rewrite_the_next_command_before_it_runs(self):
        for prefix in ("", "builtin ", "command ", "A=x ", ">log ", "false || "):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    "shopt -s expand_aliases\n" + prefix + "alias verify=holds\n"
                    "holds first true\nfalse && verify skipped true\n", paths=True))
        self.assertEqual(len(list(runner["assertion_sites"](
            "holds first printf alias\n", paths=True))), 1)

    def test_eval_is_not_a_statically_verifiable_command(self):
        for command in ('eval "holds skipped true"', "eval '$check skipped true'",
                        "eval \"$script\"", 'builtin eval "holds skipped true"',
                        'command eval "holds skipped true"', 'A=x eval "holds skipped true"',
                        '>log eval "holds skipped true"', "false && eval 'holds skipped true'"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    f"holds first true\nif false; then\n {command}\nfi", paths=True))
        with self.assertRaises(ValueError):
            list(runner["assertion_sites"]('holds first eval "test 1 = 1"', paths=True))
        for direct in ("holds first test 1 = 1", "holds first test eval = eval"):
            self.assertEqual(len(list(runner["assertion_sites"](direct, paths=True))), 1)

    def test_dynamic_fragments_do_not_form_a_proven_command(self):
        for command in ('$(echo ho)lds', 'ho$(printf lds)', 'h$(printf old)s', 'ho"$(printf lds)"',
                        'MODE=x ho$(printf lds)', '>out ho$(printf lds)', '"$prefix"lds', 'ho"$suffix"', '${prefix}lds', 'ho$suffix',
                        '"$prefix$suffix"', '$prefix$suffix', '>"$log" "$prefix$suffix"',
                        'A[0]=x "$prefix$suffix"', 'MODE=x "$prefix$suffix"'):
            for context in ('{}', 'false && {}', 'if false; then {}; fi'):
                with self.subTest(command=command, context=context), self.assertRaises(ValueError):
                    body = context.format(command + ' skipped true')
                    list(runner["assertion_sites"](
                        'prefix=ho\nsuffix=lds\nholds first true\n' + body, paths=True))

    def test_indirect_calls_with_appended_names_are_not_ignored(self):
        for command in ("false && $cmd second true", "( $cmd second false )",
                        "if false; then $cmd second true; fi"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    "holds first true\ncmd=ho\ncmd+=lds\n" + command, paths=True))

    def test_indirect_command_need_not_have_an_assignment(self):
        for setup in ("", "for cmd in holds; do\n", "read cmd\n"):
            with self.subTest(setup=setup), self.assertRaises(ValueError):
                end = "done\n" if setup.startswith("for") else ""
                list(runner["assertion_sites"](
                    "holds first true\n" + setup + "false && $cmd second true\n" + end,
                    paths=True))

    def test_multiline_assignment_cannot_hide_a_check(self):
        for quote in ("'", '"'):
            for prefix, more, command in (("", "", "holds"), ("", " SECOND=two", "holds"),
                                          ("", " 2>/dev/null", "holds"), ("2>/dev/null ", "", "holds"),
                                          ("", "", "$(echo holds)"), ("2>/dev/null ", "", "$(echo holds)")):
                with self.subTest(quote=quote, more=more, prefix=prefix, command=command):
                    body = f"""holds first true
if [ "$1" = yes ]; then
    {prefix}MODE={quote}a
b
c{quote}{more} {command} last true
fi
"""
                    for flag, expected in (("yes", ["first", "last"]), ("no", ["first"])):
                        out = subprocess.check_output(
                            ["bash", "-c", 'holds() { echo "$1"; }\n' + body, "test", flag], text=True)
                        self.assertEqual(out.splitlines(), expected)
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](body, paths=True))

    def test_external_assertions_have_no_local_source_line(self):
        for command in ("source /dev/stdin", ". /dev/stdin", "builtin source /dev/stdin",
                        "command . /dev/stdin", "so\\\nurce /dev/stdin", '. "$script"'):
            with self.subTest(command=command):
                script = "holds first true\n" + command
                with tempfile.TemporaryFile() as source:
                    source.write(b"holds second true\n")
                    source.seek(0)
                    out = subprocess.check_output(["bash", "-c",
                        'holds() { echo "$1"; }\nscript=/dev/stdin\n' + script],
                        stdin=source, text=True, timeout=5)
                self.assertEqual(out.splitlines(), ['first', 'second'])
                with self.assertRaises(ValueError):
                    list(runner["assertion_sites"](script, paths=True))

    def test_deferred_dispatch_cannot_waive_a_missing_check(self):
        for command in ("trap", "builtin trap", "command trap", "tr'ap'", "tr\\\nap",
                        "2>/dev/null trap", "MODE=on trap"):
            with self.subTest(command=command):
                body = f"""holds first true
if [ "$1" = yes ]; then
    {command} 'holds last true' EXIT
fi
"""
                script = 'holds() { echo "$1"; }\n' + body
                for flag, expected in (("yes", ["first", "last"]), ("no", ["first"])):
                    self.assertEqual(subprocess.check_output(
                        ["bash", "-c", script, "test", flag], text=True).splitlines(), expected)
                with self.assertRaises(ValueError):
                    list(runner["assertion_sites"](body, paths=True))

    def test_callback_commands_cannot_supply_a_static_path(self):
        for command in ("mapfile -C callback", "readarray -C callback", "bind -x key:callback"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                list(runner["assertion_sites"]("holds first true\n" + command, paths=True))

    def test_unset_special_parameter_cannot_promote_an_argument(self):
        for prefix in ("", "MODE=x ", "> /dev/null ", "MODE=x " + chr(92) + "\n  "):
            for guard in ("true", "false"):
                source = "holds first true\n" + guard + " && " + prefix + "$! holds second true\n:"
                with self.subTest(prefix=prefix, guard=guard):
                    ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1" >&2; }\n' + source],
                                         text=True, capture_output=True, check=True, timeout=5)
                    self.assertEqual("second" in ran.stderr.splitlines(), guard == "true")
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](source, paths=True))

    def test_positional_condition_inside_check_cannot_hide_a_nested_check(self):
        import subprocess
        for arg in ("$1", "$@", "${1}"):
            for guard in ("true", "false"):
                with self.subTest(arg=arg, guard=guard):
                    source = ('holds() {\n  echo "$1"\n}\n'
                              'nested() {\n  holds second true\n}\n'
                              'wrapper() {\n  if ' + guard + '; then\n'
                              '    if "' + arg + '"; then\n      :\n    fi\n  fi\n'
                              '  holds first true\n}\nwrapper nested\n')
                    run = subprocess.run(["bash", "-c", source], text=True,
                                         capture_output=True, check=True, timeout=5)
                    self.assertEqual("second" in run.stdout.splitlines(), guard == "true")
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](source, paths=True))

    def test_positional_dispatch_cannot_conceal_a_check(self):
        for arg in ("$1", "$@", "$*", "$2", "$9"):
            with self.subTest(arg=arg), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    'wrapper() { "' + arg + '" second true; }\n'
                    'holds first true\nfalse && wrapper holds\n', paths=True))

    def test_positional_dispatch_after_redirect_or_continuation(self):
        for prefix in ("> /dev/null ", "true && " + chr(92) + "\n", "2>log "):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    'dispatch() {\n  ' + prefix + '"$@"\n}\n'
                    'holds first true\nfalse && dispatch check "A" true\n', paths=True))

    def test_split_command_name_cannot_use_an_argument_slash_as_path_evidence(self):
        fold = chr(92) + "\n"
        for prefix in ("", "A=x ", ">/dev/null ", "A=x >/dev/null " + fold):
            for command in ('"$cmd"$suffix/abc', '"$cmd"l$end/abc', '""$cmd$suffix/abc'):
                source = ('cmd=ho\nsuffix="lds second"\nend="ds second"\nholds first true\n' +
                          prefix + command + ' true\n')
                with self.subTest(prefix=prefix, command=command):
                    ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1" >&2; }\n' + source],
                                         text=True, capture_output=True, check=True, timeout=5)
                    self.assertEqual(ran.stderr.splitlines(), ["first", "second/abc"])
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](source, paths=True))

    def test_composed_bash_words_cannot_hide_a_check(self):
        fold = chr(92) + "\n"
        for prefix in ("", "A=x ", "2>/dev/null ", "A=x 2>/dev/null " + fold):
            for name in ('""$\'\\x68olds\'', "''$'h'olds", 'h""$\'olds\'', "h$'ol'ds"):
                source = "holds first true\ntrue && " + prefix + name + " second true\n"
                with self.subTest(prefix=prefix, name=name):
                    ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1"; }\n' + source],
                                         text=True, capture_output=True, check=True, timeout=5)
                    self.assertEqual(ran.stdout.splitlines(), ["first", "second"])
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](source, paths=True))

    def test_inventory_covers_real_bash_dispatch_or_declines_it(self):
        fold = chr(92) + "\n"
        names = ('"$1"', '$@', '$*', '$1', '$! holds', 'h$!olds', '"h"olds', 'h""olds',
                 "h$'olds'", r"""""$'\x68olds'""", '"$cmd"$suffix/abc', 'absent* holds',
                 '@(absent)file holds', '{holds,second}', r'h\olds', 'ho' + fold + 'lds', 'holds')
        prefixes = ('', 'A=x ', 'A=x ' + fold, 'A=x ' + fold + 'B=y ', '>/dev/null ',
                    '2>/dev/null ', 'A=x 2>/dev/null ' + fold, '2>/dev/null A=x ',
                    '> /dev/null ' + fold + 'A=x ' + fold, '3>/dev/null 2>&3 ',
                    'A=$((1)) ', 'A=$((1 + (2))) ', 'A=$((3)) B=x ' + fold,
                    'A=$(printf 1) ', 'A=\"$(printf 1)\" ', 'A=$((1)) 2>/dev/null ')
        guards = ('true && ', 'if true; then\n', '')
        setup = ['exec 8>&1', 'holds(){ echo "$caseid" >&8; }', 'set -- holds',
                 'cmd=ho', 'suffix="lds second"']
        cases = []
        script = list(setup)
        for guard, prefix, name in product(guards, prefixes, names):
            code = guard + prefix + name + " second true\n"
            if guard.startswith("if"):
                code += "fi\n"
            script.extend([f"caseid={len(cases)}", code])
            cases.append(code)
        ran = subprocess.run(["bash", "-O", "extglob", "-O", "nullglob", "-p"],
                             input="\n".join(script), cwd=self.cache, text=True,
                             capture_output=True, check=True, timeout=10)
        self.assertEqual(ran.stderr, "")
        self.assertEqual(ran.stdout.splitlines(), list(map(str, range(len(cases)))))
        for code in cases:
            with self.subTest(code=code):
                try:
                    paths = list(runner["assertion_sites"]("holds first true\n" + code, paths=True))
                except ValueError:
                    continue
                self.assertGreaterEqual(len(paths), 2)

    def test_positional_call_after_continued_assignment(self):
        fold = chr(92) + "\n"
        for leading in ("A=x ", "A=x B=y ", "A=x " + fold + "B=y "):
            for call in ('"$1"', '"$@"', '$1', '$*', '"$1"lds'):
                arg = "ho" if call.endswith("lds") else "holds"
                source = "set -- " + arg + "\nholds first true\ntrue && " + leading + fold + call + " second true"
                with self.subTest(leading=leading, call=call):
                    ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1"; }\n' + source],
                                         text=True, capture_output=True, check=True, timeout=5)
                    self.assertEqual(ran.stdout.splitlines(), ["first", "second"])
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](source, paths=True))

    def test_forwarding_helpers_cannot_hide_a_nested_check(self):
        helpers = ('not() { ! "$@"; }\nstep() { shift 2; "$@"; }\n'
                   'holds() { echo "$1" >&2; shift; "$@"; }\n')
        for prefix in ("! not ", "not not ", "step label log ", "A=x not ",
                       "not " + chr(92) + "\n  ", "not step label log "):
            for guard in ("true", "false"):
                source = "holds first true\n" + guard + " && " + prefix + "holds second true\n:"
                with self.subTest(prefix=prefix, guard=guard):
                    ran = subprocess.run(["bash", "-pc", helpers + source], text=True,
                                         capture_output=True, check=True, timeout=5)
                    self.assertEqual("second" in ran.stderr.splitlines(), guard == "true")
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](helpers + source, paths=True))

    def test_forwarding_never_counts_a_redirection_as_an_argument(self):
        helpers = 'not() { ! "$@"; }\nstep() { shift 2; "$@"; }\n'
        for form in ("not {} ", "step {} label log ", "step label {} log ",
                     "step label log {} ", "not step label {} log "):
            for redirect in ("2>/dev/null", "> /dev/null", "2>&1", "3<>tmp"):
                code = form.format(redirect) + "holds second true"
                with self.subTest(code=code):
                    ran = subprocess.run(["bash", "-pc", 'exec 8>&1; holds(){ echo "$1" >&8; }\n' +
                                          helpers + code + "\n:"], cwd=self.cache,
                                         capture_output=True, text=True, check=True, timeout=5)
                    self.assertEqual(ran.stdout.splitlines(), ["second"])
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](helpers + "holds first true\nfalse && " +
                                                       code + "\n", paths=True))

    def test_holds_predicate_cannot_hide_a_nested_check(self):
        for call in ("predicate", "not predicate", "step label log predicate", "eval predicate"):
            with self.subTest(call=call):
                program = ("predicate() {\n  if false; then\n    holds nested true\n  fi\n"
                           "  return 0\n}\nholds outer " + call + "\n")
                with self.assertRaises(ValueError):
                    list(runner["assertion_sites"](program, paths=True))

    def test_predicates_cannot_delegate_to_shell_dispatchers(self):
        for prefix in ("not", "step label log", "not step label log"):
            for dispatcher in ("builtin eval", "command eval", "builtin command eval"):
                with self.subTest(prefix=prefix, dispatcher=dispatcher):
                    text = ('holds first true\ntrue && ' + prefix + ' ' + dispatcher +
                            ' holds second true\n')
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](text, paths=True))

    def test_step_requires_two_stable_argument_positions(self):
        helpers = 'not() { ! "$@"; }\nstep() { shift 2; "$@"; }\n'
        for args in ("$args", "label $empty log", "{label,log}", '"$@"', "label*"):
            with self.subTest(args=args), tempfile.TemporaryDirectory() as root:
                for name in ("label1", "label2"):
                    Path(root, name).touch()
                source = (helpers + 'args="label log"; empty=; set -- label log\nholds first true\n' +
                          "true && step " + args + " holds second true\n")
                ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1"; }\n' + source],
                                     cwd=root, text=True, capture_output=True, check=True, timeout=5)
                self.assertEqual(ran.stdout.splitlines(), ["first", "second"])
                with self.assertRaises(ValueError):
                    list(runner["assertion_sites"](source, paths=True))

    def test_dynamic_forwarding_is_not_static_evidence(self):
        for command in ('not "$predicate"', 'not step name log "$predicate"',
                        'step name log not "$predicate"', 'not h"$rest"'):
            source = ('not() { ! "$@"; }\nstep() { shift 2; "$@"; }\n'
                      'predicate=holds\nrest=olds\nholds first true\nfalse && ' +
                      command + ' second true\n')
            with self.subTest(command=command), self.assertRaises(ValueError):
                list(runner["assertion_sites"](source, paths=True))

    def test_expansion_at_the_effective_command_position(self):
        fold = chr(92) + "\n"
        for prefix in ("", "A=x ", ">/dev/null ", "A=x 2>/dev/null ",
                       ">/dev/null A=x ", "A=x " + fold + ">/dev/null "):
            for name in ("{holds,second}", "{hol" + fold + "ds,second}"):
                source = "holds first true\ntrue && " + prefix + name + " true\n"
                with self.subTest(prefix=prefix, name=name):
                    ran = subprocess.run(["bash", "-pc", 'exec 3>&1; holds(){ echo "$1" >&3; }\n' +
                                          source], text=True,
                                         capture_output=True, check=True, timeout=5)
                    self.assertEqual(ran.stdout.splitlines(), ["first", "second"])
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](source, paths=True))

    def test_redirected_commands_use_the_same_dispatch_rules(self):
        for redirect in ("> /dev/null", "2>&1", '>"$log" < "$input"', 'A=1 2>log',
                         '2>>"log file" MODE=on', '3<&0 >out', '&>out'):
            for call in ('"$cmd"', '$cmd', 'h"$suffix"', '"$@"', '"${cmd}"'):
                with self.subTest(redirect=redirect, call=call), self.assertRaises(ValueError):
                    list(runner["assertion_sites"](
                        'cmd=holds\nholds first true\nfalse && ' + redirect +
                        ' ' + call + ' skipped true\n', paths=True))
        self.assertEqual(len(list(runner["assertion_sites"](
            'holds first true\n> "$log" echo "$cmd"\n', paths=True))), 1)

    def test_continuations_resolve_the_whole_command_before_dispatch(self):
        fold = chr(92) + "\n  "
        for prefix in ("MODE=x ", "MODE=x " + fold + "X=y ", 'MODE="a b" ', ">out "):
            with self.subTest(prefix=prefix), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    'cmd=holds\nholds first true\nfalse && ' + prefix + fold +
                    '"$cmd" skipped true\n', paths=True))
        self.assertEqual(len(list(runner["assertion_sites"](
            'holds first true\nMODE=x echo ' + fold + '"$cmd"\n', paths=True))), 1)

    def test_only_shell_continuations_can_hide_an_argument(self):
        for line in ("# note ", "  # ", "echo ok # note ", "true;# note ",
                     "echo ok " + chr(92), "echo " + chr(92) * 3):
            with self.subTest(line=line), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    "holds first true\n" + line + chr(92) + '\n"$cmd" skipped true\n',
                    paths=True))
        for line in ("echo '# data' ", 'echo "# data" ', "echo word#data ", "echo " + chr(92) + "# "):
            with self.subTest(line=line):
                self.assertEqual(len(list(runner["assertion_sites"](
                    "holds first true\n" + line + chr(92) + '\n"$cmd"\n', paths=True))), 1)

    def test_last_command_precedes_the_end_of_its_scope(self):
        for close in ("; }", "; } # end", "; } >log"):
            source = ("wrapped() {\n  holds first true\n  if false; then\n"
                      "    holds skipped true; fi" + close + "\nwrapped\n")
            with self.subTest(close=close):
                paths = list(runner["assertion_sites"](source, paths=True))
                self.assertEqual(paths, [frozenset({(5, 2)}), frozenset({(5, 4)})])

    def test_alternative_case_patterns_are_not_commands(self):
        for empty in ("''", '""'):
            source = ("holds first true\ncase x in\n  " + empty +
                      " | *Z*) return 1 ;;\nesac\nholds last true\n")
            self.assertEqual(len(list(runner["assertion_sites"](source, paths=True))), 2)

    def test_extended_patterns_cannot_hide_dispatch(self):
        for prefix in ("@(absent)file", "+(absent)", "?(absent)file",
                       "*(absent)file", "!(present)file", "abc@(foo|bar)"):
            source = "holds first true\n" + prefix + " holds second true\n"
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as root:
                ran = subprocess.run(["bash", "-O", "extglob", "-O", "nullglob", "-pc",
                                      'holds(){ echo "$1"; }\n' + source],
                                     cwd=root, text=True, capture_output=True, check=True, timeout=5)
                self.assertEqual(ran.stdout.splitlines(), ["first", "second"])
                with self.assertRaises(ValueError):
                    list(runner["assertion_sites"](source, paths=True))
        quoted = 'holds first true\necho "@(literal)" # +(comment)\n'
        self.assertEqual(len(list(runner["assertion_sites"](quoted, paths=True))), 1)

    def test_pattern_operators_across_physical_lines(self):
        fold = chr(92) + "\n"
        for operator in "@+?!*":
            for separator in [fold, fold * 2]:
                pattern = operator + separator + "(absent)file"
                source = "holds first true\n" + pattern + " holds second true\n"
                with self.subTest(pattern=pattern), tempfile.TemporaryDirectory() as root:
                    ran = subprocess.run(["bash", "-O", "extglob", "-O", "nullglob", "-pc",
                                          'holds(){ echo "$1"; }\n' + source],
                                         cwd=root, text=True, capture_output=True, check=True, timeout=5)
                    self.assertEqual(ran.stdout.splitlines(), ["first", "second"])
                    with self.assertRaises(ValueError):
                        list(runner["assertion_sites"](source, paths=True))
        quoted = 'holds first true\necho "@' + fold + '(literal)"\n'
        self.assertEqual(len(list(runner["assertion_sites"](quoted, paths=True))), 1)

    def test_command_glob_may_disappear_before_dispatch(self):
        for prefix in ("absent*", "absent?", "absent[ab]", "absent/*"):
            source = ("shopt -s nullglob\nholds first true\nif true; then\n  " +
                      prefix + " holds second true\nfi\n")
            with self.subTest(prefix=prefix), tempfile.TemporaryDirectory() as root:
                ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1"; }\n' + source],
                                     cwd=root, text=True, capture_output=True, check=True, timeout=5)
                self.assertEqual(ran.stdout.splitlines(), ["first", "second"])
                with self.assertRaises(ValueError):
                    list(runner["assertion_sites"](source, paths=True))

    def test_braced_helpers_do_not_parse_every_closing_parenthesis(self):
        context = runner["selftest_context"]
        for opening in ("probe() {", "function probe {", "function probe() {"):
            source = opening + "\n  a=$(true)\n  b=$(true)\n}\nholds next true\n"
            with self.subTest(opening=opening), patch.object(
                    context, "complete_fragment", wraps=context.complete_fragment) as parse:
                self.assertEqual(list(runner["assertion_sites"](source, paths=True)),
                                 [frozenset({(5,)})])
                self.assertEqual(parse.call_count, 1)
        for opening, closing in (("probe() (", ")"), ("probe()\n{", "}")):
            source = opening + "\n  (true)\n" + closing + "\nholds next true\n"
            self.assertEqual(list(runner["assertion_sites"](source, paths=True)),
                             [frozenset({(len(source.splitlines()),)})])

    def test_unknown_suffix_cannot_hide_a_check(self):
        for suffix in ("; holds missing true", " && probe", " >$(probe)", "; : $(probe)"):
            with self.subTest(suffix=suffix), self.assertRaises(ValueError):
                list(runner["assertion_sites"]("unused() { :; }" + suffix + "\n", paths=True))

    def test_bash_function_boundary_precedes_the_next_statement(self):
        for close in (":; }; :", ":; } && :", ":; } > /dev/null; :", "{ :; }; }; :",
                      "echo 'x; }'; }; :", "echo \"${x:-none}\"; }; :"):
            for guard in ("true", "false"):
                source = ("holds first true\nunused() {\n  " + close +
                          "\nif " + guard + "; then\n  holds second true\nfi\n{ :;\n}\n")
                with self.subTest(close=close, guard=guard):
                    ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1"; }\n' + source],
                                         text=True, capture_output=True, check=True, timeout=5)
                    self.assertEqual("second" in ran.stdout.splitlines(), guard == "true")
                    paths = list(runner["assertion_sites"](source, paths=True))
                    self.assertEqual(paths, [frozenset({(1,)}), frozenset({(5,)})])

    def test_next_function_cannot_reset_an_unresolved_scope(self):
        for close in ("true; }", "true; } # end", "true; } >log"):
            source = ("holds first true\nunused() {\n  " + close +
                      "\nif false; then\n  holds missing true\nfi\nother() { true; }\n")
            with self.subTest(close=close):
                self.assertEqual(len(list(runner["assertion_sites"](source, paths=True))), 2)
        with self.assertRaises(ValueError):
            list(runner["assertion_sites"](
                "outer() {\n  inner() { true; }\n  holds missing true\n}\n", paths=True))

    def test_helper_end_cannot_swallow_a_following_check(self):
        for close in ("}", "} # end helper", "}\t# end", "} >out", "} 2>&1", "};", "   }"):
            with self.subTest(close=close):
                source = ("unused() {\n  true\n" + close +
                          "\nif false; then\n  holds outside true\nfi\n")
                self.assertEqual(len(list(runner["assertion_sites"](source, paths=True))), 1)

    def test_expansions_can_consume_slashes_without_invoking_a_file(self):
        for command in ('"${cmd/X/s}"', '"${cmd//X/s}"', '"${cmd##*/}"',
                        '"$(/bin/echo holds)"', '"${cmd:-/bin/false}"'):
            with self.subTest(command=command), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    'cmd=holdX\nholds first true\nfalse && ' + command + ' skipped true\n',
                    paths=True))

    def test_pathname_expansion_can_call_a_wrapper(self):
        for word in ("too?s", "to*", "t[o]ols", "t[!b]ols", "*"):
            for prefix in ("", "false && ", ">out ", "ENV=a "):
                with self.subTest(word=word, prefix=prefix), self.assertRaises(ValueError):
                    list(runner["assertion_sites"](
                        "tools() {\n  holds item true\n}\nholds first true\n" +
                        prefix + word + "\n", paths=True))
        self.assertEqual(len(list(runner["assertion_sites"](
            "cat <<'TEXT'\n* list item\nTEXT\nholds first true\n", paths=True))), 1)

    def test_legacy_command_substitutions_cannot_name_an_assertion(self):
        for command in ('`printf holds`', '"`printf holds`"', 'ho`printf lds`', '>"log" `printf holds`'):
            with self.subTest(command=command), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    "holds first true\nfalse && " + command + " skipped true\n", paths=True))

    def test_command_prefix_can_be_partly_quoted_before_field_splitting(self):
        for prefix in ('"h"', "'h'", 'h"o"', '"ho"l', 'h' + chr(92) + 'o'):
            for start in ('', 'MODE=x ', '>out '):
                with self.subTest(prefix=prefix, start=start), self.assertRaises(ValueError):
                    text = prefix.replace('"', '').replace("'", '').replace(chr(92), '')
                    cmd = 'holds'[len(text):] + ' skipped'
                    list(runner["assertion_sites"](
                        f'cmd="{cmd}"\nholds first true\nfalse && {start}{prefix}$cmd/ true\n',
                        paths=True))

    def test_unquoted_expansion_can_split_before_any_suffix(self):
        for suffix in ("/suffix", ".sh", ":arg", "=", "+", "!", '"/suffix"', "'/suffix'",
                       '"/"suffix', "'/'suffix", '"."sh', "'!'"):
            for prefix in ("", "MODE=x ", ">out ", "MODE=x " + chr(92) + "\n  ", '""', "''", '""\'\''):
                with self.subTest(suffix=suffix, prefix=prefix), self.assertRaises(ValueError):
                    list(runner["assertion_sites"](
                        'cmd="holds skipped"\nholds first true\nfalse && ' + prefix +
                        '$cmd' + suffix + ' true\n', paths=True))
        self.assertEqual(len(list(runner["assertion_sites"](
            'holds first true\n"$dir/tool" data\n', paths=True))), 1)

    def test_brace_expansion_is_not_a_known_executable(self):
        for word in ("ho{lds,pe}", "{holds,other}", "ho{l..p}ds"):
            with self.subTest(word=word), self.assertRaises(ValueError):
                list(runner["assertion_sites"](
                    "holds first true\nfalse && " + word + " skipped true\n", paths=True))

    def test_a_child_failure_survives_a_successful_parent(self):
        fixtures = runner["pieces"]()[1]["fixtures"]
        checks = fixtures[fixtures.index("assertion_passed() {"):fixtures.index("# The newest review")]
        checks += fixtures[fixtures.index("holds() {"):].split("\n}", 1)[0] + "\n}\n"
        checks = checks.replace("FAILURES + 1", "FAILURES+1")
        for guard in ("true", "false"):
            with self.subTest(guard=guard), tempfile.TemporaryDirectory() as work:
                def prepare(group, root):
                    root.mkdir()
                    script = ('WORK="$1"\nFAILURES=0\n' + checks +
                              f'( holds child {guard} )\nholds parent true\n'
                              'echo passed >"$WORK/finished"\n')
                    (root / "run-group").write_text(script)
                    return "launcher"
                # Failure reporting must stand even if the plan missed the call.
                with patch.dict(runner["run"].__globals__, prepare=prepare,
                                fingerprint=lambda *_: "key", assertion_sites=lambda *a, **kw: []):
                    result = runner["run"](guard, Path(work), self.cache, "", self.acquire)
                self.assertEqual(result, guard == "true")
                self.assertEqual((self.cache / (guard + "-key")).exists(), guard == "true")

    def test_split_loop_inputs_remain_distinct(self):
        for between in ("\n", "\n # input values\n\n  ", " # variable\n"):
            program = "for n" + between + "in a b; do\n  holds item true\ndone\n"
            with self.subTest(between=between):
                iterations = {}
                required = list(runner["assertion_sites"](program, paths=True, iterations=iterations))
                self.assertEqual(len(required), 2)
                site = len(program.splitlines()) - 1
                self.assertEqual(iterations[site], [(("n", "a"),), (("n", "b"),)])

    def test_continued_loop_header(self):
        script = "for n in first " + chr(92) + "\n second third; do\n  holds item true\ndone\n"
        self.assertEqual(list(runner["assertion_sites"](script)), [3, 3, 3])

    def test_repeated_input_cannot_replace_another_in_nested_calls(self):
        fixtures = runner["pieces"]()[1]["fixtures"]
        checks = fixtures[fixtures.index("assertion_passed() {"):fixtures.index("# The newest review")]
        checks += fixtures[fixtures.index("holds() {"):].split("\n}", 1)[0] + "\n}\n"
        for change in (":", 'if [ "$n" = 05 ]; then n=0; fi', 'if [ "$n" = 05 ]; then continue; fi'):
            with self.subTest(change=change), tempfile.TemporaryDirectory() as work:
                def prepare(group, root):
                    root.mkdir()
                    script = 'WORK="$1"\nFAILURES=0\n' + checks + """
nested() {
  for item
  in 'a b' c; do
    holds "same" true
  done
}
for n in none 0 05; do
  CHANGE
  nested
done
echo passed >"$WORK/finished"
"""
                    (root / "run-group").write_text(script.replace("CHANGE", change))
                    return "launcher"
                with patch.dict(runner["run"].__globals__, prepare=prepare, fingerprint=lambda *_: "key"):
                    group = "original" if change == ":" else "changed"
                    result = runner["run"](group, Path(work), self.cache, "", self.acquire)
                self.assertEqual(result, change == ":")

    def assert_loop_receipt(self, script):
        # Use Bash itself as the independent source of executed line numbers.
        setup = 'exec 3>&1 1>/dev/null; holds() { echo "$((BASH_LINENO[0]-1))" >&3; }\n'
        ran = subprocess.run(["bash", "-p"], input=setup + script, text=True,
                             capture_output=True, check=True, timeout=10)
        calls = ran.stdout.splitlines()
        self.assertEqual(len(calls), 2)
        required = list(runner["assertion_sites"](script, paths=True))
        log = self.cache / "assertions"
        log.write_text(ran.stdout)
        self.assertEqual(runner["missing_assertions"](required, self.cache), [])
        log.write_text(calls[0] + "\n")
        self.assertEqual(runner["missing_assertions"](required, self.cache), [[(int(calls[1]),)]])

    def test_array_words_are_not_shell_commands(self):
        for opening in ('items=(', 'items+=(', 'declare -a items=('):
            for word in ('done', 'do', '}', 'holds'):
                with self.subTest(opening=opening, word=word):
                    self.assert_loop_receipt('for x in a b; do\n  ' + opening + '\n    ' +
                                             word + '\n  )\n  holds "$x" true\ndone\n')
        with self.assertRaises(ValueError):
            list(runner["assertion_sites"]('holds first true\nitems=(\n $(holds nested true)\n)\n',
                                           paths=True))

    def test_patterns_do_not_count_as_scope_boundaries(self):
        for keyword in ("done", "do", "}", "for", "while", "until"):
            for ending in (" )", " | other )"):
                with self.subTest(keyword=keyword, ending=ending):
                    script = ('for x in a b; do\n  case "$x" in\n  ' + keyword + ending +
                              ' : ;;\n  esac\n  holds "$x" true\ndone\n')
                    self.assert_loop_receipt(script)

    def test_case_body_and_ordinary_calls_still_require_coverage(self):
        for text in ("case x in\n  done ) holds skipped true ;;\nesac",
                     "case x in\n  x) : ;;\n  done ) holds skipped true ;;\nesac"):
            with self.subTest(text=text), self.assertRaises(ValueError):
                list(runner["assertion_sites"]("holds first true\n" + text, paths=True))
        script = 'echo note # ;;\nholds "second )" true'
        self.assertEqual(len(list(runner["assertion_sites"](script, paths=True))), 1)

    def test_quoted_data_cannot_close_a_loop_or_define_helpers(self):
        for quote in ("'", '"'):
            for data in ("done", "}", "else", "holds ghost true", "phantom() {", "for x in y; do"):
                with self.subTest(quote=quote, data=data):
                    script = (f"for x in a b; do\n  echo {quote}text\n{data}\nend{quote}\n"
                              '  holds "$x" true\ndone\n')
                    self.assert_loop_receipt(script)

    def test_here_document_does_not_change_the_callers_scope(self):
        for opening, end in (("<<'EOF'", "EOF"), ('<<-"END"', "\tEND"), ("<<EOF", "EOF"),
                             ("<<EOF # data", "EOF"), ("<<'EOF' >/dev/null", "EOF"),
                             ("<<EOF;", "EOF"), ("<<A <<EOF\nA", "EOF")):
            with self.subTest(opening=opening):
                script = (f"for x in a b; do\n  cat {opening}\ndone\nholds ghost true\n{end}\n"
                          '  holds "$x" true\ndone\n')
                self.assert_loop_receipt(script)
        with self.assertRaises(ValueError):
            list(runner["assertion_sites"](
                'holds first true\ncat <<EOF\n$(holds second true)\nEOF\n', paths=True))

    def test_arithmetic_does_not_consume_following_assertions(self):
        for command in ("((1 << 2))", "((value <<= 1))", "echo $((1 << 2))",
                        "((1 << (1 + 1)))", "echo $(( ${a:-0} - ${b:-0} ))",
                        'echo "$(( $(printf 2) - 1 ))"'):
            script = f"holds first true\n{command}\nholds second true\n"
            with self.subTest(command=command):
                required = list(runner["assertion_sites"](script, paths=True))
                (self.cache / "assertions").write_text("1:0\n")
                self.assertEqual(runner["missing_assertions"](required, self.cache), [[(3,)]])

    def test_nested_shifts_cannot_hide_a_later_assertion(self):
        for arithmetic in ("echo $[1 << true\n]", "echo ${a[1 << true\n]}",
                           "a[1 << true\n]=hello", "echo $[1\n << true ]",
                           "(( x = 1 << true\n))", "(( x = 1\n << true ))",
                           "echo $((1 << true\n))", "echo $((1\n << true ))"):
            for guard in ("true", "false"):
                program = ("holds first true\n" + arithmetic +
                           "\nif " + guard + "; then\n  holds second true\nfi\ntrue\n")
                with self.subTest(arithmetic=arithmetic, guard=guard):
                    ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1"; }\n' + program],
                                         text=True, capture_output=True, check=True, timeout=5)
                    self.assertEqual("second" in ran.stdout.splitlines(), guard == "true")
                    with self.assertRaisesRegex(ValueError, "ambiguous nested redirection"):
                        list(runner["assertion_sites"](program, paths=True))

    def test_incomplete_documents_never_authorize_a_prefix(self):
        for command in ("cat <<EOF", "cat <<A <<B\nA", "cat <<-'MARK'"):
            with self.subTest(command=command), self.assertRaises(ValueError):
                list(runner["assertion_sites"](f"holds first true\n{command}\nholds second true\n",
                                               paths=True))

    def test_comment_boundary_agrees_with_bash_after_escapes(self):
        for separator in (" ", "\t", ";", "&", "|", "(", ")", "<", ">"):
            for count in (1, 2, 3):
                word = "word" + chr(92) * count + separator
                program = f"holds first true\necho {word}#; holds second true\n"
                probe = subprocess.run(["bash", "-p", "-c", 'holds() { echo "$1"; }\n' + program],
                                       cwd=self.cache, capture_output=True, text=True, timeout=3)
                if count % 2:
                    self.assertEqual(probe.returncode, 0, probe.stderr)
                    self.assertIn("second", probe.stdout.splitlines())
                elif probe.returncode:
                    continue
                with self.subTest(word=word):
                    if "second" in probe.stdout.splitlines():
                        with self.assertRaises(ValueError):
                            list(runner["assertion_sites"](program, paths=True))
                    else:
                        self.assertEqual(len(list(runner["assertion_sites"](program, paths=True))), 1)

    def test_document_terminator_split_before_a_conditional_check(self):
        for split in range(1, 4):
            for guard in ("true", "false"):
                end = "true"[:split] + chr(92) + "\n" + "true"[split:]
                script = ("holds first true\ncat <<true\n" + end + "\nif " + guard +
                          "; then\n  holds second true\nfi\ntrue\n")
                with self.subTest(split=split, guard=guard):
                    ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1"; }\n' + script],
                                         text=True, capture_output=True, check=True, timeout=5)
                    self.assertEqual("second" in ran.stdout.splitlines(), guard == "true")
                    with self.assertRaisesRegex(ValueError, "continued here-document"):
                        list(runner["assertion_sites"](script, paths=True))
                    quoted = script.replace("<<true", "<<'true'")
                    self.assertEqual(len(list(runner["assertion_sites"](quoted, paths=True))), 1)

    def test_expanding_document_cannot_hide_calls(self):
        for expansion in ("$(\nholds second true\n)", "`\nholds second true\n`",
                          "$" + chr(92) + "\n(holds second true)"):
            for prefix in ("", "cat <<LITERAL <<EOF\ndata\nLITERAL\n"):
                script = "holds first true\n" + (prefix or "cat <<EOF\n") + expansion + "\nEOF\n"
                with self.subTest(script=script), self.assertRaises(ValueError):
                    list(runner["assertion_sites"](script, paths=True))
                quoted = script.replace("<<EOF", "<<'EOF'")
                self.assertEqual(len(list(runner["assertion_sites"](quoted, paths=True))), 1)

    def test_split_tokens_cannot_hide_a_conditional_assertion(self):
        for keyword in ("if", "then", "holds"):
            for cut in range(1, len(keyword)):
                for breaks in (1, 2):
                    for guard in ("true", "false"):
                        token = keyword[:cut] + (chr(92) + "\n") * breaks + keyword[cut:]
                        body = f"if {guard}; then holds second true; fi".replace(keyword, token)
                        prefix = "echo 'a\nb'; " if breaks == 2 else 'echo "a\nb"; '
                        script = f"holds first true\n{prefix}{body}\n"
                        with self.subTest(script=script):
                            ran = subprocess.run(["bash", "-pc", 'holds(){ echo "$1"; }\n' + script],
                                                 text=True, capture_output=True, check=True, timeout=5)
                            self.assertEqual("second" in ran.stdout.splitlines(), guard == "true")
                            with self.assertRaises(ValueError):
                                list(runner["assertion_sites"](script, paths=True))

    def test_continued_arguments_cannot_end_a_loop(self):
        for text in ("done", "}", "else", "fi"):
            for prefix in ("echo ", "printf '%s' ", "echo one " + chr(92) + "\n two "):
                with self.subTest(text=text, prefix=prefix):
                    script = ("for x in a b; do\n  " + prefix + chr(92) +
                              "\n" + text + '\n  holds "$x" true\ndone\n')
                    self.assert_loop_receipt(script)

    def test_loop_after_multiline_text_keeps_its_inputs(self):
        for quote in ("'", '"'):
            for join in (";", " &&", " ||"):
                with self.subTest(quote=quote, join=join):
                    output = "false" if join == " ||" else "echo"
                    script = (f"{output} {quote}a\nend{quote}{join} for x in a b; do\n"
                              '  holds "$x" true\ndone\n')
                    self.assert_loop_receipt(script)

    def test_shell_removes_quotes_from_the_entire_heredoc_delimiter(self):
        for delimiter in (r"\EOF", r"E\OF", 'E"OF"', "E'OF'", "E''OF", '"E"O\\F'):
            with self.subTest(delimiter=delimiter):
                script = (f"for x in a b; do\ncat <<{delimiter}\ndone\nEOF\n"
                          '  holds "$x" true\ndone\n')
                self.assert_loop_receipt(script)

    def test_literal_loop_requires_every_iteration(self):
        script = 'for attempt in first second; do\n  check "try $attempt" true\ndone\n'
        required = list(runner["assertion_sites"](script, paths=True))
        log = self.cache / "assertions"
        log.write_text("2\n")
        self.assertEqual(runner["missing_assertions"](required, self.cache), [[(2,)]])
        log.write_text("2\n2\n")
        self.assertEqual(runner["missing_assertions"](required, self.cache), [])

    def test_wrapper_calls_need_their_own_success(self):
        script = 'wrapper() {\n  holds "$1" true\n}\nouter() {\n  wrapper "$1"\n}\nouter one\nouter two\n'
        self.assertEqual(list(runner["assertion_sites"](script)), [7, 8])

    def test_only_a_complete_schedule_can_publish_a_pass(self):
        def exercise(order, success=True):
            target = self.cache / "receipt"
            target.unlink(missing_ok=True)
            jobs = {"one": "a", "two": "b"}
            def plan(items, *_):
                items.pop("two")  # The scheduler must not redefine the expected set.
                return order

            with patch.dict(runner["main"].__globals__, ROOT=self.cache, schedule=plan,
                            pieces=lambda: ("", {"fixtures": ""}), sections=lambda _: jobs), \
                    patch.dict("os.environ", SELFTEST_COPY=str(self.cache),
                               SELFTEST_PASS=str(target)), patch("sys.argv", ["test", str(self.cache)]), \
                    patch("signal.signal"), patch.object(runner["selftest_context"], "contexts",
                                                         return_value=("receipt-env", "worker-env")), \
                    patch.object(runpy, "run_path", return_value={"capacity": lambda: 1,
                                                                  "worker": self.acquire}), \
                    patch.dict(runner["main"].__globals__, attempt=lambda *args: success):
                result = runner["main"]()
            self.assertEqual(target.exists(), result == 0)
            return result

        for order in ([], ["one"], ["one", "one"], ["one", "two", "one"], ["one", "other"]):
            with self.subTest(order=order):
                self.assertNotEqual(exercise(order), 0)
        for order in (["one", "two"], ["two", "one"]):
            self.assertEqual(exercise(order), 0)
            self.assertNotEqual(exercise(order, False), 0)

    def test_schedule(self):
        jobs = {"short": "a", "new": "bb", "long": "ccc", "retry": "d"}
        def order():
            return list(runner["schedule"](jobs, self.cache))

        self.assertEqual(order(), list(jobs))
        tiny = {"text": "# notes" * 100, "calls": "run a\nrun b\n"}
        self.assertEqual(runner["schedule"](tiny, self.cache, "run() { :; }"), ["calls", "text"])
        for name, duration in (("short", 80), ("long", 2), ("removed", 900), ("retry", 1)):
            runner["remember_time"](self.cache, name, duration)
        (self.cache / "retry.pending").touch()
        for bad in (b"NaN", b"inf", b"-1", b"0", b"", b"invalid", b"\xff"):
            (self.cache / "new.seconds").write_bytes(bad)
            self.assertEqual(order(), ["retry", "short", "new", "long"])
        (self.cache / "new.pending").touch()
        self.assertEqual(order(), ["retry", "new", "short", "long"])
        for name in ("long", "retry"):
            (self.cache / (name + ".seconds")).unlink()
        (self.cache / "retry.pending").unlink()
        (self.cache / "new.pending").unlink()
        jobs["short"] = jobs.pop("short")
        self.assertEqual(order()[0], "short")

    def test_replay_measured_groups_without_rescanning_sources(self):
        # Synthetic costs in arbitrary units. The longest source is cheapest.
        jobs = {str(n): "x" * (10 - n) for n in range(1, 10)}
        costs = {name: int(name) ** 2 for name in jobs}
        for name, cost in costs.items():
            runner["remember_time"](self.cache, name, cost)

        def finish(order):
            self.assertCountEqual(order, jobs)
            slots = [0] * 3
            for name in order:
                heapq.heapreplace(slots, slots[0] + costs[name])
            return max(slots)

        by_length = sorted(jobs, key=lambda n: -len(jobs[n]))
        shuffled = [finish(random.Random(seed).sample(list(jobs), len(jobs)))
                    for seed in range(31)]
        # No source text is needed when every group has an observation.
        measured = runner["schedule"](dict.fromkeys(jobs), self.cache)
        self.assertLess(finish(measured), finish(by_length))
        self.assertLess(finish(measured), statistics.median(shuffled))
        (self.cache / "1.pending").touch()
        self.assertEqual(runner["schedule"](jobs, self.cache)[0], "1")

    def test_equal_observations_keep_the_declared_order(self):
        for name in ("simple", "many"):
            runner["remember_time"](self.cache, name, 5)
        jobs = {"simple": "true", "many": "run a\nrun b\n"}
        self.assertEqual(runner["schedule"](jobs, self.cache, "run() { :; }"), list(jobs))

    def test_contended_groups_leave_workers_available(self):
        def prepare(group, root):
            root.mkdir()
            (root / "run-group").write_text("echo passed > finished")
            return "launcher"

        with tempfile.TemporaryDirectory() as work, patch.dict(
                runner["run"].__globals__, {"prepare": prepare, "fingerprint": lambda *_: "key"}):
            lock = (self.cache / "busy-key.lock").open("a")
            self.addCleanup(lock.close)
            fcntl.flock(lock, fcntl.LOCK_EX)
            original = runner["attempt"]
            attempts = []
            def execute(group, *args):
                attempts.append(group)
                if group == "free" or len(attempts) >= 3:
                    (self.cache / "busy-key").write_text("key")
                    lock.close()
                return original(group, *args)

            with patch.dict(runner["run_groups"].__globals__, {"attempt": execute}):
                self.assertTrue(runner["run_groups"](["busy", "free", "later"], 1, Path(work), self.cache, "", self.acquire))
            self.assertEqual(attempts, ["busy", "free", "busy", "later"])
            self.assertFalse((Path(work) / "busy-work").exists())

    def test_another_worker_can_retry_while_the_first_is_busy(self):
        short = threading.Event()
        slow = threading.Event()
        retried = threading.Event()
        attempts = []

        def execute(group, parent, cache, environment, key, acquire):
            attempts.append(group)
            if group == "retry":
                if key is None:
                    return "key" if short.wait(3) else False
                retried.set()
                return True
            if group == "slow":
                slow.set()
                return retried.wait(3)
            if group == "short":
                short.set()
                return slow.wait(3)
            return retried.is_set()

        with patch.dict(runner["run_groups"].__globals__, {"attempt": execute}):
            self.assertTrue(runner["run_groups"](
                ["retry", "short", "slow", "last"], 2, self.cache, self.cache, "", self.acquire))
        self.assertEqual(attempts.count("retry"), 2)

    def test_prepare_failure_leaves_other_work_runnable(self):
        jobs = {"ready": "run", "broken": "run"}
        attempted = []
        def prepare(group, root):
            attempted.append(group)
            if attempted == ["broken"]:
                raise OSError("missing input")
            return "launcher"

        for name in jobs:
            (self.cache / (name + "-key")).write_text("key")
        with patch.dict(runner["run_groups"].__globals__, {
                "prepare": prepare, "fingerprint": lambda *_: "key"}):
            self.assertFalse(runner["run_groups"](
                ["broken", "ready"], 1, self.cache, self.cache, "", self.fail))
            self.assertEqual(attempted, ["broken", "ready"])
            self.assertEqual(runner["schedule"](jobs, self.cache), ["broken", "ready"])
            self.assertTrue(runner["run"]("broken", self.cache, self.cache, "", self.fail))
            self.assertEqual(runner["schedule"](jobs, self.cache), ["ready", "broken"])

    def test_direct_call_never_returns_a_busy_key_as_success(self):
        for interrupt in (False, True):
            with self.subTest(interrupt=interrupt), tempfile.TemporaryDirectory() as work:
                name = "stop" if interrupt else "retry"
                record = self.cache / (name + "-key")
                with record.with_suffix(".lock").open("a") as lock:
                    fcntl.flock(lock, fcntl.LOCK_EX)
                    def waiting(_):
                        if not interrupt:
                            record.write_text("key")
                            fcntl.flock(lock, fcntl.LOCK_UN)
                        return interrupt

                    with patch.dict(runner["run"].__globals__, {
                            "prepare": lambda *_: "launcher", "fingerprint": lambda *_: "key"}), \
                            patch.object(runner["STOP"], "wait", side_effect=waiting) as wait:
                        result = runner["run"](name, Path(work), self.cache, "env", self.acquire)
                    self.assertIs(result, not interrupt)
                    wait.assert_called_once()
                    self.assertEqual(record.exists(), not interrupt)

    def test_interruption(self):
        def prepare(group, root):
            root.mkdir()
            (root / "run-group").write_text("sleep 10")
            return "launcher"

        stop = runner["STOP"]
        self.addCleanup(stop.clear)
        with tempfile.TemporaryDirectory() as work, patch.dict(
                runner["run"].__globals__, {"prepare": prepare}), patch.object(
                    stop, "wait", return_value=True):
            self.assertFalse(runner["run"]("task", Path(work), self.cache, "env", self.acquire))
        self.assertTrue((self.cache / "task.pending").exists())
        self.assertFalse((self.cache / "task.seconds").exists())

    def test_pass_cache_and_failure(self):
        def execute(command):
            def prepare(group, root):
                root.mkdir()
                (root / "run-group").write_text(command)
                return "launcher"

            with tempfile.TemporaryDirectory() as work, patch.dict(
                    runner["run"].__globals__, {"prepare": prepare}):
                return runner["run"]("task", Path(work), self.cache, "env", self.acquire)

        timing = self.cache / "task.seconds"
        pending = self.cache / "task.pending"
        self.assertFalse(execute("exit 0"))
        self.assertTrue(pending.exists())
        self.assertFalse(timing.exists())
        self.assertTrue(execute("echo passed > finished"))
        self.assertFalse(pending.exists())
        self.assertGreater(float(timing.read_text()), 0)
        timing.write_text("100")
        self.assertTrue(execute("echo passed > finished"))
        self.assertEqual(timing.read_text(), "100")
        self.assertFalse(execute("exit 1"))
        self.assertTrue(pending.exists())
        self.assertEqual(timing.read_text(), "100")


if __name__ == "__main__":
    unittest.main()
