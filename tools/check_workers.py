"""One concurrency limit for the standards repository's own full checks across copies."""
from contextlib import contextmanager, ExitStack
import fcntl
import os
import re
from pathlib import Path
import time


def capacity():
    return min(8, max(1, (os.cpu_count() or 2) - 2))


@contextmanager
def worker(stop=None):
    """The kernel releases the lock on exit, including an interrupted test."""
    directory = Path.home() / ".cache" / "CodingStandards" / "checks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as stack:
        slots = [stack.enter_context((directory / str(i)).open("a")) for i in range(capacity())]
        while stop is None or not stop.is_set():
            for slot in slots:
                try:
                    fcntl.flock(slot, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    continue
                try:
                    yield slot
                finally:
                    fcntl.flock(slot, fcntl.LOCK_UN)
                return
            if stop is None:
                time.sleep(0.25)
            else:
                stop.wait(0.25)
        yield None

def inherited():
    """Only share a slot passed by the parent fault probe."""
    try:
        info = os.fstat(int(os.environ["STANDARDS_PROBE_FD"]))
        directory = Path.home() / ".cache" / "CodingStandards" / "checks"
        return any(os.path.samestat(info, path.stat()) for path in directory.iterdir())
    except (KeyError, ValueError, OSError):
        return False


def sibling_busy(cache, batch, progress):
    """Link the parent's execution lock. It stays locked until publication or exit."""
    execution = progress.parent
    if not re.fullmatch(r"[a-f0-9]{64}\.partial", execution.name):
        return False
    owner = execution.with_suffix(".lock")
    claim = Path(cache) / (batch + ".owner")
    try:
        if not owner.is_file() or owner.is_symlink():
            return False
        claim.parent.mkdir(exist_ok=True)
        for _ in range(2):
            try:
                os.link(owner, claim)
                return False
            except FileExistsError:
                if claim.is_symlink() or not claim.is_file() or claim.samefile(owner):
                    return False
                with claim.open("rb") as current:
                    try:
                        fcntl.flock(current, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    except BlockingIOError:
                        return True
                    # An interrupted owner leaves a link but no lock. Never
                    # remove a replacement installed while opening this one.
                    if os.path.samestat(os.fstat(current.fileno()), claim.stat()):
                        claim.unlink()
    except OSError:
        pass
    return False


def run_during_base_check(cache, batch, progress, candidate, published):
    if not sibling_busy(cache, batch, progress):
        return False
    start = time.monotonic()
    candidate()
    # Wait one candidate duration, at least one second, without a worker.
    # Missing or incomplete evidence always falls back to our own probes.
    now = time.monotonic()
    deadline = now + max(1.0, now - start)
    while time.monotonic() < deadline and not published():
        if not sibling_busy(cache, batch, progress):
            break
        time.sleep(0.25)
    return True
