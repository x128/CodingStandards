"""Check actual documentation against temporary scripts without executing them."""
from pathlib import Path
import runpy
import tempfile
from types import SimpleNamespace
import unittest


class References(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "CodingStandards"
        self.root.mkdir()
        self.guide = self.root / "AGENTS.md"
        self.world = SimpleNamespace(project=tmp.name, lib=str(self.root / "templates/review/lib"))
        checker = runpy.run_path(str(Path(__file__).with_name("whole-way.py")))
        self.check = checker["texts_name_what_is_there"]
        self.broken = checker["Broken"]

    def test_bare_reference_still_reads_script(self):
        self.guide.write_text("Run `sample.sh`.")
        (self.root / "sample.sh").write_bytes(b"\xff")
        with self.assertRaises(UnicodeDecodeError):
            self.check(self.world)

    def test_other_argument_count_does_not_confirm_a_command(self):
        script = self.root / "allocate.sh"
        for count, args in [(1, "task"), (2, "task 4")]:
            self.guide.write_text(f"Run `allocate.sh {args}`.")
            source = ('case "$#:${1:-}" in\n  1:case|1:task) ;;\n  2:case|2:task) ;;\nesac\n'
                      'kind="$(lookup task)"\n')
            script.write_text(source)
            self.check(self.world)
            script.write_text(source.replace(f"{count}:task", f"{count}:tasks"))
            with self.assertRaisesRegex(self.broken, "allocate.sh knows no task"):
                self.check(self.world)

    def test_partial_dispatch_keeps_other_commands_and_wildcards(self):
        script = self.root / "allocate.sh"
        self.guide.write_text("Run `allocate.sh status` and `allocate.sh task 2`.")
        script.write_text('if [ "$1" = status ]; then exit; fi\n'
                          'case "$#:${1:-}" in\n  1:task|*:task) ;;\nesac\n')
        self.check(self.world)

    def test_option_in_nested_standard(self):
        self.guide.touch()
        guide = self.root / "standards/examples/guide.md"
        guide.parent.mkdir(parents=True)
        guide.write_text("Use `tools/page.py` for the report, with\n`--after <revision>` for changes.")
        script = self.root / "tools/page.py"
        script.parent.mkdir()
        script.write_text('parser.add_argument("--after")')
        self.check(self.world)
        script.write_text('parser.add_argument("--after-date")')
        with self.assertRaisesRegex(self.broken, "page.py knows no --after"):
            self.check(self.world)

    def test_shared_arguments(self):
        self.guide.write_text('Run `a.sh "--input=a b"` and `b.sh --input`.')
        for name in ("a.sh", "b.sh"):
            (self.root / name).write_text('. "$LIB_DIR/args.sh"')
        shared = self.root / "args.sh"
        source = 'case "$SCRIPT:$1" in\n  *:--in|*:--input) shift ;;\nesac'
        shared.write_text(source)
        self.check(self.world)
        shared.write_text(source.replace("*:--input", "a.sh:--input"))
        with self.assertRaisesRegex(self.broken, "b.sh knows no --input") as error:
            self.check(self.world)
        self.assertNotIn("a.sh knows no", str(error.exception))

    def test_help_example_does_not_declare_options(self):
        self.guide.write_text("Run `demo.sh --live --gone`.")
        script = self.root / "demo.sh"
        for start, end in [("cat <<TEXT", "TEXT"), ("cat <<-'HELP'", "\tHELP")]:
            with self.subTest(start=start):
                script.write_text(start + '\ncase "$1" in\n--gone) shift ;;\nesac\n' +
                                  end + '\n[ "$1" = --live ]\n')
                with self.assertRaisesRegex(self.broken, "demo.sh knows no --gone") as error:
                    self.check(self.world)
                self.assertNotIn("knows no --live", str(error.exception))

    def test_longer_and_unrelated(self):
        for name, parser, unrelated in [
            ("run.sh", 'case "${1:-}" in\n  --input|--other) shift ;;\nesac',
             'echo --input\nother --input\necho [ "$1" = --input ]'),
            ("run.sh", '[ $# -eq 2 ] && [ "${2:-}" = --input ]',
             '# [ "$1" = --input ]\nother --input\necho [ "$1" = --input ]'),
            ("run.py", 'parser.add_argument("-i", "--input")',
             'print("--input")\nrun(["other", "--input"])'),
            ("run.py", 'if "--input" in sys.argv: pass',
             'if "--input" in settings: pass'),
        ]:
            with self.subTest(parser=parser):
                self.guide.write_text(f"Run `{name} --input=example`.")
                script = self.root / name
                script.write_text(parser)
                self.check(self.world)
                script.write_text(parser.replace("--input", "--input-path") + "\n" + unrelated)
                with self.assertRaisesRegex(self.broken, "knows no --input"):
                    self.check(self.world)

    def test_indirect_and_optional(self):
        for text in ('Run `example.sh [--input path]...`.',
                     'Run `example.sh [--input]`.',
                     'Run `example.sh --input\n  <path>`.',
                     'Pass `--input <path>` to `example.sh`.',
                     'Give `--input` to `example.sh`.'):
            with self.subTest(text=text):
                self.guide.write_text(text)
                script = self.root / "example.sh"
                script.write_text('[ "$1" = --input ]')
                self.check(self.world)
                script.write_text('[ "$1" = --input-path ]')
                with self.assertRaisesRegex(self.broken, "knows no --input"):
                    self.check(self.world)

    def test_separate_commands_in_a_fence(self):
        self.guide.write_text("```bash\nexample.sh --input\nother --ignored\n```")
        script = self.root / "example.sh"
        script.write_text('case "$#:${1:-}" in\n  0:|1:--input) ;;\nesac')
        self.check(self.world)
        script.write_text('case "$#:${1:-}" in\n  0:|1:--inputs) ;;\nesac')
        with self.assertRaisesRegex(self.broken, "knows no --input"):
            self.check(self.world)

    def test_options_in_the_same_instruction(self):
        self.guide.write_text("Run `example.py <file>`. Add `--input name`.\n"
                              "- In a different task use `--ignored`.\n\n"
                              "Use `example.py`. For `/qa` use `--other`.")
        script = self.root / "example.py"
        source = ('for name, default in (("input", None), ("out", "")):\n'
                  '    options.add_argument("--" + name, default=default)')
        script.write_text(source)
        self.check(self.world)
        script.write_text(source.replace('"input"', '"inputs"'))
        with self.assertRaisesRegex(self.broken, "knows no --input"):
            self.check(self.world)

    def test_environment_prefix(self):
        for command in ('MODE=demo example.py --web',
                        'MODE="a b" RUN=1 python3 example.py --web',
                        'env RUN=1 python3 example.py --web'):
            with self.subTest(command=command):
                self.guide.write_text(f"```bash\n{command}\n```")
                script = self.root / "example.py"
                script.write_text('if "--web" in sys.argv: pass')
                self.check(self.world)
                script.write_text('if "--web-long" in sys.argv: pass')
                with self.assertRaisesRegex(self.broken, "knows no --web"):
                    self.check(self.world)
        self.guide.write_text('```bash\necho "example.py --web"\n```')
        self.check(self.world)

    def test_shared_retry_options_belong_to_each_entry_point(self):
        self.guide.write_text('For a retry use `--past-limit`, giving `--because "<reason>"`.')
        source = 'case "$1" in\n  --past-limit) ;;\n  --because) ;;\nesac'
        for name in ("autotests.sh", "review.sh", "land.sh"):
            (self.root / name).write_text(source)
        self.check(self.world)
        for name in ("autotests.sh", "review.sh", "land.sh"):
            for flag in ("--past-limit", "--because"):
                path = self.root / name
                path.write_text(source.replace(flag, flag + "-other") + f"\necho {flag}\ntool {flag}")
                with self.assertRaisesRegex(self.broken, f"{name} knows no {flag}"):
                    self.check(self.world)
                path.write_text(source)

    def test_script_and_subcommand(self):
        self.guide.write_text("Run `example.sh inspect`.")
        with self.assertRaisesRegex(self.broken, "no such script"):
            self.check(self.world)
        (self.root / "example.sh").write_text("case $1 in\n  inspection) : ;;\nesac")
        with self.assertRaisesRegex(self.broken, "knows no inspect"):
            self.check(self.world)


if __name__ == "__main__":
    unittest.main()
