"""Observe legacy project harnesses which call xcodebuild directly."""
import os
from pathlib import Path
import re
import shlex
import signal
import sys
import time

from device_time import LaunchFailures, final_result, save_interruption, selected_device


def destination(line):
    """Read the destination from xcodebuild's echoed invocation in an older harness."""
    if line.startswith(b"E2E iOS destination: "):
        return line.split(b": ", 1)[1].decode(errors="replace")
    if b"xcodebuild" not in line:
        return None
    try:
        args = shlex.split(line.decode(errors="replace"))
    except ValueError:
        return None
    if args and Path(args[0]).name == "xcrun":
        args.pop(0)
        if args[:1] in (["--sdk"], ["-sdk"]):
            del args[:2]
    if (not args or Path(args[0]).name != "xcodebuild"
            or not {"-destination", "test", "test-without-building"}.intersection(args)):
        return None
    # A new command always ends the previous streak, even without a device name.
    return selected_device(args) or ""


def watch(parent, pid, base, device, timeout):
    deadline = time.monotonic() + timeout if timeout else None
    marker = base.with_suffix(".launch-failure")
    running = base.with_suffix(".go")
    cases = LaunchFailures(record=True)
    candidates = None
    single = None
    token = os.environ.get("E2E_IOS_LOG_TOKEN", "").encode()
    managed = False
    incomplete = b""
    last_output = time.monotonic()
    final_size = None
    with base.with_suffix(".log").open("rb") as stream:
        while os.getppid() == parent and parent != 1:
            # A surviving writer can keep appending after the launcher exits.
            # Drain the final snapshot, including its unterminated last line.
            if final_size is None and not running.exists():
                final_size = os.fstat(stream.fileno()).st_size
            finished = final_size is not None
            remaining = max(0, final_size - stream.tell()) if finished else 65536
            data = stream.read(min(65536, remaining))
            lines = (incomplete + data).split(b"\n")
            incomplete = lines.pop()[-4096:]
            if data:
                last_output = time.monotonic()
            elif incomplete and (finished or (final_result.search(incomplete)
                                 and time.monotonic() - last_output >= min(.5, timeout / 2 if timeout else .5))):
                lines.append(incomplete)
                incomplete = b""
            for line in lines:
                if token and line in (token + b" begin", token + b" end"):
                    managed = line.endswith(b" begin")
                    candidates = single = None
                    cases.reset()
                    continue
                if managed:
                    continue
                parsed = cases.parse_prefix(line)
                selected = destination(parsed[0])
                if selected is not None:
                    candidates = selected if selected.startswith("iOS candidates: ") else None
                    single = None if candidates else selected
                    cases.reset()
                hint = None if candidates else single or device
                cases.observe(line, held=hint, parsed=parsed)
                if cases.streak >= cases.limit:
                    try:
                        label = cases.affected_device(hint, candidates)
                        save_interruption(marker, label, cases.reason(), cases.completed)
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
                for _ in range(10):
                    time.sleep(.1)
                    if os.getppid() != parent:
                        return
                    # A child can outlive the group leader. A live group retains its ID.
                    os.killpg(pid, 0)
                    if not running.exists():
                        try:
                            os.getpgid(pid)
                        except ProcessLookupError:
                            continue
                        return  # The reaped leader's PID has been reused.
                os.killpg(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass


if __name__ == "__main__":
    parent = os.getppid()
    watch(parent, int(sys.argv[1]), Path(sys.argv[2]), sys.argv[3], int(sys.argv[4]))
