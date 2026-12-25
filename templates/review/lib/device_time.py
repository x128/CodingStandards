"""Bound device operations and gaps in an XCTest stream, never the build or the whole suite."""
from collections import defaultdict
import math
import os
import re
import selectors
import signal
import subprocess
import sys
import time


def seconds(name, default):
    value = float(os.environ.get(name, default))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


def run(device, args):
    tests = args[0] == "xcodebuild" and "test-without-building" in args
    if not tests and args[0] not in ("adb", "xcrun"):
        raise ValueError("expected adb, xcrun or xcodebuild test-without-building")
    if args[0] == "adb" and (len(args) < 4 or args[1:3] != ["-s", device]):
        raise ValueError("use adb -s DEVICE COMMAND on the held device")
    if tests:
        limit = seconds("DEVICE_IDLE_TIMEOUT", 240)
        phase = "before first test"
    else:
        limit = seconds("DEVICE_COMMAND_TIMEOUT", 120)
        phase = " ".join(args[:3]) if args[0] == "xcrun" else ("adb emu kill" if args[3:5] == ["emu", "kill"] else "adb " + args[3])

    cancelled = 0
    forwarding = False

    def stop(sig, frame):
        nonlocal cancelled
        if sig != signal.SIGALRM:
            cancelled = sig
        if forwarding:
            raise TimeoutError("output interrupted")

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGALRM):
        signal.signal(sig, stop)

    child = subprocess.Popen(args, start_new_session=True,
                             stdout=subprocess.PIPE if tests else None,
                             stderr=subprocess.PIPE if tests else None)
    try:
        until = time.monotonic() + limit
        active = defaultdict(list)
        case_limit = seconds("DEVICE_CASE_TIMEOUT", 1800) if tests else None
        fragments = defaultdict(bytes)
        with selectors.DefaultSelector() as stream:
            if tests:
                for pipe in (child.stdout, child.stderr):
                    stream.register(pipe, selectors.EVENT_READ)
            while not cancelled:
                if stream.get_map():
                    ready = stream.select(.1)
                    if not ready and child.poll() is not None:
                        return child.returncode if child.returncode >= 0 else 128 - child.returncode
                    for key, _ in ready:
                        data = os.read(key.fd, 65536)
                        if not data:
                            stream.unregister(key.fileobj)
                            if active and key.fileobj is child.stdout:
                                phase = "lost test output"
                                active.clear()
                                until = time.monotonic() + limit
                        else:
                            output = sys.stdout if key.fileobj is child.stdout else sys.stderr
                            try:
                                forwarding = True
                                signal.setitimer(signal.ITIMER_REAL, limit)
                                pending = memoryview(data)
                                while pending:
                                    pending = pending[os.write(output.fileno(), pending):]
                            except TimeoutError:
                                return 128 + cancelled if cancelled else 124
                            finally:
                                signal.setitimer(signal.ITIMER_REAL, 0)
                                forwarding = False
                            lines = (fragments[key.fd] + data).split(b"\n")
                            fragment = lines.pop()[-4096:]
                            if re.fullmatch(rb"Test Case '.+' (passed|failed|skipped).*\.", fragment):
                                lines.append(fragment)
                                fragment = b""
                            fragments[key.fd] = fragment
                            for line in lines:
                                event = re.search(rb"Test [Cc]ase '(.+)' (started|passed|failed|skipped)\b", line)
                                if not event:
                                    continue
                                name, state = event.groups()
                                if state == b"started":
                                    active[name].append(time.monotonic())
                                else:
                                    if name in active:
                                        active[name].pop(0)
                                        if not active[name]:
                                            del active[name]
                                    until = time.monotonic() + limit
                                    phase = "between tests or after the last result"
                else:
                    try:
                        result = child.wait(timeout=.1)
                        return result if result >= 0 else 128 - result
                    except subprocess.TimeoutExpired:
                        pass
                if active and time.monotonic() - min(t[0] for t in active.values()) >= case_limit:
                    print(f"{device}: missing test result after {case_limit:g}s", file=sys.stderr)
                    return 124
                if not active and time.monotonic() >= until:
                    print(f"{device}: {phase} timed out after {limit:g}s", file=sys.stderr)
                    return 124
        return 128 + cancelled
    finally:
        if child.returncode is None:
            # Keep the process leader unreaped until escalation so its ID cannot be recycled.
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(child.pid, sig)
                except ProcessLookupError:
                    break
                except PermissionError:
                    if child.poll() is None:
                        raise
                    break
                if sig == signal.SIGTERM:
                    time.sleep(.2)
            child.wait()


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1], sys.argv[2:]))
    except (OSError, ValueError, IndexError) as error:
        sys.exit(f"device_time.py DEVICE COMMAND ...: {error}")
