"""One concurrency limit for the standards repository's own full checks across copies."""
from contextlib import contextmanager, ExitStack
import fcntl
import os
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
