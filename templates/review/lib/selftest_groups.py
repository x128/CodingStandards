"""Run independent parts of the loop self-test on private copies of their inputs."""
import concurrent.futures
import fcntl
import hashlib
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[3]
LIB = Path("templates/review/lib")
SCRIPT = LIB / "selftest.sh"
GROUPS = ("review", "publish", "setup", "update", "tools")
# Remove setup files from the actual inputs of the loop tests as well as their key.
SETUP = ("README.md", "templates/README.md", "update.sh", "tools/acts.sh",
         "templates/review/project/command-guard.py", "templates/review/lib/setup-check.sh",
         "templates/review/lib/setup.md", "templates/review/lib/pre-push",
         "templates/review/lib/permissions.py")


def pieces():
    chunks = re.split(r"^# suite: (\w+)\n", (ROOT / SCRIPT).read_text(), flags=re.M)
    if chunks[1::2] != ["fixtures", *GROUPS, "finish"]:
        raise ValueError("unexpected self-test sections")
    return chunks[0], dict(zip(chunks[1::2], chunks[2::2]))


def prepare(group, root):
    launcher, parts = pieces()
    shutil.copytree(ROOT, root, symlinks=True)
    if group in ("review", "publish"):
        for name in SETUP:
            (root / name).unlink(missing_ok=True)
    program = ('set -uo pipefail\nLIB_DIR="$(cd "$(dirname "$0")" && pwd -P)" || exit 1\n'
               'WORK="$1"; shift\n' + parts["fixtures"] + parts[group] + parts["finish"] +
               'echo passed >"$WORK/finished"\n')
    (root / SCRIPT).write_text(program)
    return launcher


def fingerprint(root, launcher, environment):
    digest = hashlib.sha256()
    def add(data):
        digest.update(len(data).to_bytes(8, "big"))
        digest.update(data)
    add(launcher.encode())
    add(environment.encode())
    for path in sorted(root.rglob("*")):
        add(os.fsencode(path.relative_to(root)))
        add(str(path.lstat().st_mode).encode())
        if path.is_symlink():
            add(os.fsencode(os.readlink(path)))
        elif path.is_file():
            add(path.read_bytes())
    return digest.hexdigest()


def run(group, parent, cache, environment):
    root, work = parent / group, parent / (group + "-work")
    launcher = prepare(group, root)
    key = fingerprint(root, launcher, environment)
    record = cache / f"{group}-{key}"
    with record.with_suffix(".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if record.is_file() and record.read_bytes() == key.encode():
            print(f"── {group}: identical inputs passed earlier", flush=True)
            return True
        print(f"── {group}: running", flush=True)
        interrupted = cache / (group + ".pending")
        interrupted.touch()
        work.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("SELFTEST_")}
        result = subprocess.run(["bash", root / SCRIPT, work], cwd=work, env=env)
        end = work / "finished"
        if result.returncode or not end.is_file() or end.read_text() != "passed\n":
            print(f"FAIL  {group}: no complete pass", flush=True)
            return False
        with tempfile.NamedTemporaryFile(dir=cache, delete=False) as out:
            out.write(key.encode())
        os.replace(out.name, record)
        interrupted.unlink(missing_ok=True)
        print(f"── {group}: passed", flush=True)
        return True


def main():
    if ROOT != Path(os.environ["SELFTEST_COPY"]) or (ROOT / ".git").exists():
        raise SystemExit("Run selftest.sh from the standards checkout")
    parent = Path(sys.argv[1])
    target = os.environ.get("SELFTEST_PASS")
    cache = (Path(target).parent if target else parent) / "groups"
    cache.mkdir(parents=True, exist_ok=True)
    versions = [subprocess.check_output([tool, "--version"], text=True).splitlines()[0]
                for tool in ("git", "bash", "jq")]
    environment = repr((platform.platform(), sys.version, versions, [
        (key, os.getenv(key)) for key in ("PATH", "HOME", "LANG", "LC_ALL", "EVAL_PROVIDER",
                                          "EVAL_FALLBACK", "CLAUDE_CONFIG_DIR")]))
    order = sorted(("setup", "tools", "update", "review", "publish"), key=lambda group: not (cache / (group + ".pending")).exists())
    if set(order) != set(GROUPS):
        raise SystemExit("incomplete self-test order")
    with concurrent.futures.ThreadPoolExecutor(3) as pool:
        results = list(pool.map(lambda group: run(group, parent, cache, environment), order))
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
