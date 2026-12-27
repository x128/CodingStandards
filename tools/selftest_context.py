"""Identify a verification environment without keeping its settings in the receipt."""
import hashlib
import os
from pathlib import Path
import platform
import stat
import subprocess
import sys


INPUT_ROOTS = ("templates", "tools", ".claude", "update.sh", ".githooks", "VERSION")


def context():
    versions = [subprocess.check_output([tool, "--version"], text=True).splitlines()[0]
                for tool in ("git", "bash", "jq")]
    # common.sh selects skills by session only without an explicit provider.
    implicit_codex = not os.getenv("EVAL_PROVIDER") and bool(os.getenv("CODEX_THREAD_ID"))
    return repr((platform.platform(), sys.version, versions, implicit_codex, [
        (key, os.getenv(key)) for key in ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER",
                                          "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")]))


def receipt(key, environment):
    return hashlib.sha256((key + ":" + environment).encode()).hexdigest()


def tree_key(root, paths, *settings, archive=False):
    """Use framed fields and lstat. Directory read errors must reach the caller."""
    digest = hashlib.sha256()

    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    def visit(path):
        mode = path.lstat().st_mode
        add(os.fsencode(path.relative_to(root)))
        # git archive can change writable bits. Git records executable files.
        recorded = stat.S_IFMT(mode) | (mode & stat.S_IXUSR) if archive else mode
        add(str(recorded).encode())
        if stat.S_ISLNK(mode):
            if not archive and not path.resolve(strict=True).is_relative_to(root.resolve()):
                raise ValueError(f"self-test link leaves the worker: {path}")
            add(os.fsencode(os.readlink(path)))
        elif stat.S_ISREG(mode):
            add(path.read_bytes())
        elif stat.S_ISDIR(mode):
            for child in sorted(path.iterdir()):
                visit(child)
        else:
            raise ValueError(f"unsupported self-test input: {path}")

    for setting in settings:
        add(setting.encode())
    for path in paths:
        visit(path)
    return digest.hexdigest()


if __name__ == "__main__":
    if sys.argv[1] == "--inputs":
        root = Path(sys.argv[2])
        print(tree_key(root, (root / name for name in INPUT_ROOTS), archive=True))
    else:
        print(receipt(sys.argv[1], context()))
