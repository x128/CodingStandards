"""One concurrency limit for the standards repository's own full checks across copies."""
from contextlib import contextmanager, ExitStack
import fcntl
import os
import re
from pathlib import Path
import time
import tempfile


def capacity():
    return min(8, max(1, (os.cpu_count() or 2) - 2))


def pause(stop, delay):
    if stop is None:
        time.sleep(delay)
    else:
        stop.wait(delay)


def acquire(handle):
    try:
        fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except BlockingIOError:
        return False


@contextmanager
def waiting(queue, stop):
    """Publish only locked tickets. Registration never holds up a different caller."""
    queue.mkdir(mode=0o700, parents=True, exist_ok=True)
    if stop is not None and stop.is_set():
        yield None
        return
    # Keep the old registration lock only for optional cleanup. An older
    # caller may still be between creating its ticket and locking it.
    with (queue / "register").open("a") as register:
        if acquire(register):
            for ticket in queue.glob("*.wait"):
                try:
                    with ticket.open() as handle:
                        if acquire(handle):
                            ticket.unlink(missing_ok=True)
                except FileNotFoundError:
                    continue
    with tempfile.NamedTemporaryFile(dir=queue, prefix=".joining-", delete=False) as request:
        staging = Path(request.name)
        path = None
        try:
            fcntl.flock(request, fcntl.LOCK_EX)
            name = f"{time.monotonic_ns():020d}-{os.getpid()}-{staging.name}.wait"
            path = staging.rename(queue / name)
            yield path
        finally:
            (path or staging).unlink(missing_ok=True)


# A waiter may be stopped while it still holds its ticket lock. Reserve
# capacity only while its polling loop advances. Never expire a held slot.
PULSE = 0.1
QUIET = 5 * PULSE


def available_slot(request, slots, observed):
    now = time.monotonic()
    ahead = 0
    for other in request.parent.glob("*.wait"):
        if other.name >= request.name:
            continue
        try:
            with other.open() as handle:
                if not acquire(handle):
                    stamp = os.fstat(handle.fileno()).st_mtime_ns
                    previous, since = observed.get(other, (None, now))
                    if previous != stamp:
                        observed[other] = stamp, now
                    elif now - since >= QUIET:
                        continue
                    ahead += 1
                    if ahead >= len(slots):
                        return None
                    continue
                other.unlink(missing_ok=True)
        except FileNotFoundError:
            continue
    # Leave an available place for each earlier request. A suspended
    # waiter must not prevent use of all other free places.
    for slot in slots:
        if acquire(slot):
            if not ahead:
                return slot
            fcntl.flock(slot, fcntl.LOCK_UN)
            ahead -= 1
    return None


@contextmanager
def worker(stop=None):
    """Give the oldest live request the next slot, not the next batch."""
    directory = Path.home() / ".cache" / "CodingStandards" / "checks"
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    with ExitStack() as stack:
        slots = [stack.enter_context((directory / str(i)).open("a")) for i in range(capacity())]
        slot = None
        observed = {}
        next_pulse = time.monotonic() + PULSE
        with waiting(directory.parent / "waiting", stop) as request:
            while request is not None and (stop is None or not stop.is_set()):
                if time.monotonic() >= next_pulse:
                    os.utime(request)
                    next_pulse = time.monotonic() + PULSE
                slot = available_slot(request, slots, observed)
                if slot is not None:
                    break
                before = time.monotonic()
                pause(stop, 0.02)
                # Our own suspension says nothing about another waiter.
                # Observe its pulses again before borrowing its place.
                if time.monotonic() - before >= PULSE:
                    observed.clear()
        try:
            yield slot if stop is None or not stop.is_set() else None
        finally:
            if slot is not None:
                fcntl.flock(slot, fcntl.LOCK_UN)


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
