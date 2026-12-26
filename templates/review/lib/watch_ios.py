"""Observe legacy project harnesses which call xcodebuild directly."""
import os
from pathlib import Path
import signal
import sys
import time

from device_time import LaunchFailures, save_interruption


def watch(parent, pid, base, device, timeout):
    deadline = time.monotonic() + timeout if timeout else None
    marker = base.with_suffix(".launch-failure")
    running = base.with_suffix(".go")
    cases = LaunchFailures(record=True)
    incomplete = b""
    with base.with_suffix(".log").open("rb") as stream:
        while os.getppid() == parent and parent != 1:
            # The parent removes .go after wait. Drain final output before returning.
            finished = not running.exists()
            data = stream.read(65536)
            lines = (incomplete + data).split(b"\n")
            incomplete = lines.pop()[-4096:]
            for line in lines:
                cases.observe(line)
                if cases.streak >= cases.limit:
                    try:
                        save_interruption(marker, device, cases.reason(), cases.completed)
                    except FileExistsError:
                        pass  # The timed runner supplied its own device ID and results.
                    break
            if marker.exists():
                break
            if finished and not data:
                return
            if deadline and time.monotonic() >= deadline and not finished:
                base.with_suffix(".timed-out").touch()
                break
            if not data:
                time.sleep(.1)
    if running.exists() and os.getppid() == parent and parent != 1:
        try:
            if os.getpgid(pid) == pid:
                os.killpg(pid, signal.SIGTERM)
        except ProcessLookupError:
            pass


if __name__ == "__main__":
    parent = os.getppid()
    watch(parent, int(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
