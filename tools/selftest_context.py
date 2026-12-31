"""Identify a verification environment without keeping its settings in the receipt."""
import hashlib
import os
from pathlib import Path
import platform
import shutil
import stat
import subprocess
import sys
import tempfile


INPUT_ROOTS = ("templates", "tools", ".claude", "update.sh", ".githooks", "VERSION")


SETTINGS = ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER", "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")


def worker_environment():
    """Only inherit inputs represented in the receipt. Never pass a real session ID."""
    env = {key: os.environ[key] for key in SETTINGS if key in os.environ}
    if not env.get("EVAL_PROVIDER") and os.getenv("CODEX_THREAD_ID"):
        env["CODEX_THREAD_ID"] = "selftest"
    return env


def contexts():
    env = dict(worker_environment(), TMPDIR=tempfile.gettempdir())
    versions = [subprocess.check_output([tool, "--version"], text=True, env=env).splitlines()[0]
                for tool in ("git", "bash", "jq")]
    common = platform.platform(), sys.version, versions, "CODEX_THREAD_ID" in env
    settings = [(key, env.get(key)) for key in SETTINGS]
    # Keep the base checkout's receipt format. Only group workers replace both paths.
    inherited = [pair for pair in settings if pair[0] not in ("HOME", "CLAUDE_CONFIG_DIR")]
    return repr((*common, settings)), repr((*common, inherited))


def context():
    return contexts()[0]


def receipt(key, environment):
    return hashlib.sha256((key + ":" + environment).encode()).hexdigest()


def checked_link(root, path):
    """Check each hop, including paths that leave the copy and lead back inside."""
    def follow(directory, target, active):
        if target.is_absolute():
            raise ValueError(f"absolute self-test link: {path}")
        for part in target.parts:
            if part == "..":
                if directory == root:
                    raise ValueError(f"self-test link leaves the copy: {path}")
                directory = directory.parent
            else:
                child = directory / part
                if child in active:
                    raise ValueError(f"cyclic self-test link: {path}")
                if child.is_symlink():
                    directory = follow(directory, child.readlink(), active | {child})
                else:
                    directory = child
        return directory

    raw = os.readlink(path)
    follow(path.parent, Path(raw), {path})
    path.stat()  # Let the OS enforce trailing slashes and directory components.
    return os.fsencode(raw)


def tree_key(root, paths, *settings, worker_copy=False):
    """Use framed fields and lstat. Directory read errors must reach the caller."""
    digest = hashlib.sha256()

    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)

    def visit(path):
        mode = path.lstat().st_mode
        add(os.fsencode(path.relative_to(root)))
        # git archive can change writable bits. Git records executable files.
        recorded = stat.S_IFMT(mode) | (mode & stat.S_IXUSR)
        # Only the disposable worker executes these files. Match Git modes without
        # walking the copy a second time or changing the source checkout.
        if worker_copy and (stat.S_ISDIR(mode) or stat.S_ISREG(mode)):
            wanted = 0o755 if stat.S_ISDIR(mode) or mode & stat.S_IXUSR else 0o644
            if stat.S_IMODE(mode) != wanted:
                path.chmod(wanted)
        add(str(recorded).encode())
        if stat.S_ISLNK(mode):
            add(checked_link(root, path))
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


def copy_inputs(destination):
    """Copy the exact list emitted by Git or find, including uncommitted edits."""
    names = sys.stdin.buffer.read()
    if not names.endswith(b"\0"):
        raise ValueError("missing or incomplete input list")
    for raw in names[:-1].split(b"\0"):
        path = Path(os.fsdecode(raw))
        if path.is_absolute() or ".." in path.parts or not path.parts:
            raise ValueError(f"invalid self-test path: {path}")
        target = destination / path
        parent = destination
        for part in path.parts[:-1]:
            parent /= part
            if parent.is_symlink():
                raise ValueError(f"linked self-test directory: {parent}")
            parent.mkdir(exist_ok=True)
        if target.is_symlink() or target.exists():
            raise ValueError(f"duplicate self-test path: {path}")
        shutil.copyfile(path, target, follow_symlinks=False)
        if not path.is_symlink():
            shutil.copymode(path, target)


if __name__ == "__main__":
    if sys.argv[1] == "--copy":
        copy_inputs(Path(sys.argv[2]))
    elif sys.argv[1] == "--inputs":
        root = Path(sys.argv[2])
        print(tree_key(root, (root / name for name in INPUT_ROOTS)))
    else:
        print(receipt(sys.argv[1], context()))
