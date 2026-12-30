"""Inspect metadata only, on a low disk. Never tail a task's own output."""
import heapq
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import time
import uuid


def report_size(directory):
    try:
        result = subprocess.run(
            ["du", "-sk", directory], timeout=1, check=True,
            stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
        )
        fields = result.stdout.split(maxsplit=1)
        if fields and fields[0].isdigit():
            mb = int(fields[0]) // 1024
            print(f"{directory} occupies {mb} MB across all tasks, including active work.")
            return
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    print(f"{directory} size is unknown.")


def report():
    session = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    if not session or str(uuid.UUID(session)) != session:
        return None
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or Path.cwd())
    if not project.is_absolute():
        return None
    volume = Path.cwd().stat().st_dev
    base = os.environ.get("CLAUDE_CODE_TMPDIR") or (
        "/tmp" if sys.platform == "darwin" else os.environ.get("TMPDIR") or "/tmp")
    folder = Path(base)
    if not folder.is_absolute():
        return None
    # macOS exposes its standard temporary directories through system aliases.
    if sys.platform == "darwin" and folder.parts[1:2] in (("tmp",), ("var",)):
        folder = Path("/private").joinpath(*folder.parts[1:])
    if folder.resolve(strict=True) != folder:
        return None
    uid = os.getuid()
    for part in (f"claude-{uid}", re.sub("[^A-Za-z0-9]", "-", str(project)), session, "tasks"):
        folder /= part
        meta = folder.lstat()
        if not stat.S_ISDIR(meta.st_mode) or meta.st_uid != uid or meta.st_dev != volume:
            return None
    sizes = []
    unknown = []
    skipped = 0
    count = total = 0
    complete = True
    deadline = time.monotonic() + 1
    try:
        with os.scandir(folder) as entries:
            for entry in entries:
                if time.monotonic() >= deadline:
                    complete = False
                    break
                if not entry.name.endswith(".output"):
                    continue
                try:
                    info = entry.stat(follow_symlinks=False)
                except OSError:
                    info = None
                # An output with an unknown owner cannot prove that the folder
                # is empty. Never follow a link to decide how much it occupies.
                if (info is None or not stat.S_ISREG(info.st_mode) or info.st_uid != uid
                        or info.st_nlink != 1 or info.st_dev != volume):
                    complete = False
                    skipped += 1
                    if len(unknown) < 5:
                        unknown.append(entry.name)
                    continue
                if info.st_blocks:
                    allocated = info.st_blocks * 512
                    count += 1
                    total += allocated
                    heapq.heappush(sizes, (allocated, entry.path))
                    if len(sizes) > 5:
                        heapq.heappop(sizes)
    except OSError:
        complete = False
    if not complete:
        print("Partial session inventory. Some entries could not be checked.")
    for name in sorted(unknown):
        print(f"Unknown ownership: {json.dumps(name)}")
    if skipped > len(unknown):
        print(f"Other outputs with unknown ownership: {skipped - len(unknown)}")
    if count:
        unit = "file" if count == 1 else "files"
        print(f"Session outputs examined: {count} {unit}, {total} allocated bytes.")
    elif complete:
        print("No allocated output files attributable to this session.")
    for size, name in sorted(sizes, reverse=True):
        print(f"Session output: {size} bytes allocated at {json.dumps(name)}")
    return complete


if __name__ == "__main__":
    if len(sys.argv) == 2:
        report_size(sys.argv[1])
    try:
        complete = report()
    except (OSError, ValueError, RuntimeError):
        complete = None
    if complete is None:
        print("No session output could be attributed here.")
    if not complete:
        sys.exit(1)
