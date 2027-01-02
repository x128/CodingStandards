"""Run an unmodified launcher in a private session registered before the first fork."""
import os
from pathlib import Path
import subprocess as sp
import sys
import time


def supervise(command):
    if sys.stdin.buffer.read(1) != b"+":
        return 1
    result = sp.call(command, stdin=sp.DEVNULL)
    # Keep the original leader as proof of ownership after the launcher exits.
    leader = str(os.getpid())
    delay = 0.1
    while True:
        try:
            # The observer itself must stay outside the group being counted.
            rows = sp.check_output(["ps", "-axo", "pid=,pgid=,stat="], text=True,
                                   start_new_session=True, timeout=5)
            members = {pid for pid, group, state in map(str.split, rows.splitlines())
                       if group == leader and not state.startswith("Z")}
            if members == {leader}:
                return result
        except (OSError, sp.SubprocessError, ValueError):
            pass  # An unreadable snapshot is not an empty group.
        time.sleep(delay)
        delay = min(5, delay * 2)


def main(command):
    if not command:
        sys.exit("usage: python3 run-owned.py command [arguments ...]")
    if command[0] == "--supervise":
        return supervise(command[1:])
    stop = Path(__file__).with_name("stop.sh")
    env = os.environ.copy()
    env.setdefault("REVIEW_DEVICE_CALLER", str(os.getppid()))
    with sp.Popen([sys.executable, __file__, "--supervise", *command],
                  start_new_session=True, stdin=sp.PIPE) as leader:
        with leader.stdin:
            registration = sp.run([stop, "--session", str(leader.pid)], env=env)
            if registration.returncode:
                return registration.returncode
            leader.stdin.write(b"+")
        return leader.wait()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
