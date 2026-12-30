"""Compare regression selection against temporary Git tree histories."""
import json
from pathlib import Path
import subprocess
import tempfile
import unittest

def fixture(project):
    def git(*args):
        return subprocess.check_output(['git', *args], cwd=project, text=True).strip()

    def put(name, data):
        p = project / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(data)

    def tree():
        git('add', '-A')
        return git('write-tree')

    git('init', '-q')
    put('.review/e2e.sh', b'echo "$E2E_TESTS"\n')
    put('qa/test-cases.md', b'- **TC-001 Run.** Open a project - e2e: App.opens\n')
    put('src/demo.kt', b'first\n')
    start = tree()
    yield 'empty', start, 'whole', None
    git('update-ref', 'refs/e2e/whole/01', start)
    yield 'unchanged', start, 'area', 0
    put('src/store/unsafe part.kt', b'1\n2\n')
    put('src/image.bin', b'\x00\x01')
    put('src/test/skip.kt', b'ignored\n')
    put('outside/file.kt', b'changed\n')
    put('src/note.md', b'ignored\n')
    work = tree()
    yield 'at threshold', work, 'whole', 20
    git('update-ref', 'refs/e2e/whole/02', work)
    (project / 'src/demo.kt').rename(project / 'src/after.kt')
    moved = tree()
    yield 'rename and nearest', moved, 'area', 2
    put('.review/e2e.sh', b'echo "changed $E2E_TESTS"\n')
    changed = tree()
    yield 'harness changed', changed, 'whole', 2
    git('update-ref', 'refs/e2e/whole/03', changed)
    yield 'last tied harness changed', moved, 'whole', 0
    git('update-ref', 'refs/e2e/whole/04', moved)
    yield 'last tied harness unchanged', moved, 'area', 0
    put('src/store/unsafe part.kt', b'1\n')
    yield 'deletion with changed harness', tree(), 'whole', 10
    put('.review/e2e.sh', b'echo "$E2E_TESTS"\n')
    yield 'deletion', tree(), 'area', 10

    put('src/name\tdocs/x.kt', b'code\n'*10)
    yield 'tab inside path', tree(), 'whole', 20
    put('src/name\tdocs/x.kt', b'')
    put('src/f\ng.kt', b'code\n')
    yield 'newline inside path', tree(), 'area', 11
    put('src/store/file\tname.kt', b'weighted\n')
    yield 'tab in risk path', tree(), 'whole', 21
    yield 'invalid tree', '0'*40, 'whole', None
    # A bad later snapshot must not leave the earlier area-only choice in force.
    git('update-ref', 'refs/e2e/whole/05', git('hash-object', '-w', 'src/after.kt'))
    yield 'invalid saved snapshot', moved, 'whole', None
    put('qa/test-cases.md', b'')
    yield 'invalid snapshot with empty case list', moved, 'whole', None
    put('.review/e2e.sh', b'exit 0')
    yield 'invalid snapshot with no selection support', moved, 'whole', None


class Selection(unittest.TestCase):
    def test_paths_outside_locale(self):
        lib = Path(__file__).resolve().parents[1] / "templates/review/lib/common.sh"
        with tempfile.TemporaryDirectory() as tmp:
            def git(*args, data=None):
                return subprocess.check_output(["git", *args], cwd=tmp, input=data).strip()

            # Populate the index directly so this works on Unicode-only filesystems too.
            git("init", "-q")
            old = git("write-tree")
            blob = git("hash-object", "-w", "--stdin", data=b"code\n" * 10)
            paths = [b"src/\xff.kt", b"other/\xff.kt", b"src/\xfe.md"]
            git("update-index", "-z", "--index-info",
                data=b"".join(b"100644 " + blob + b"\t" + path + b"\0" for path in paths))
            diff = git("diff", "--numstat", "-z", old, git("write-tree"))
            for locale in ("C", "C.UTF-8"):
                result = subprocess.check_output(
                    ["bash", "-c", 'set -uo pipefail; export LC_ALL="$2"; source "$1"; '
                     'app_lines "src/*" ""', "test", str(lib), locale], cwd=tmp, input=diff)
                self.assertEqual(result, b"10\n")

    def test_histories(self):
        lib = Path(__file__).resolve().parents[1] / "templates/review/lib/common.sh"
        with tempfile.TemporaryDirectory() as tmp:
            project = Path(tmp)
            (project / "config").write_text(
                'WHOLE_SET_AFTER=20\nE2E_PATHS="src/*"\nRISK_PATHS="src/store/*"\n')
            for name, tree_id, extent, lines in fixture(project):
                with self.subTest(case=name):
                    result = subprocess.run(
                        ["bash", "-c", 'set -uo pipefail; source "$1"; e2e_extent config "$2"',
                         "test", str(lib), tree_id], cwd=project, text=True,
                        check=True, capture_output=True)
                    data = json.loads(result.stdout)
                    if name.startswith("invalid"):
                        self.assertIn("cannot compare", data["why"])
                    self.assertEqual((data["extent"], data["lines"]), (extent, lines))


if __name__ == "__main__":
    unittest.main()
