"""Observe legacy project harnesses which call xcodebuild directly."""
import os
from pathlib import Path
import re
import shlex
import signal
import sys
import time

from device_time import LaunchFailures, save_interruption


def destination(line):
    """Read the destination from xcodebuild's echoed invocation in an older harness."""
    if line.startswith(b"E2E iOS destination: "):
        return line.split(b": ", 1)[1].decode(errors="replace")
    started = re.fullmatch(rb"Testing started on '(.+)'", line.strip())
    if started:
        return started[1].decode(errors="replace")
    if b"-destination" not in line or b"xcodebuild" not in line:
        return None
    try:
        args = shlex.split(line.decode(errors="replace"))
    except ValueError:
        return None
    if not args or Path(args[0]).name != "xcodebuild":
        return None
    return selected_device(args)


def selected_device(args):
    targets = [device_name(args[i+1]) if i+1 < len(args) else None
               for i, flag in enumerate(args) if flag == "-destination"]
    if len(targets) > 1:
        return "iOS candidates: " + ", ".join(t or "unknown" for t in targets)
    return targets[0] if targets else None


def device_name(spec):
    fields = {}
    for part in spec.split(","):
        key, _, value = part.partition("=")
        fields[key.strip()] = value.strip()
    return fields.get("id") or fields.get("name")


def failure_device(device, target, worker):
    if device:
        return device
    if worker:
        match = re.fullmatch(rb"\[device[- :#]+([\w.-]+)\]", worker, re.I)
        if match:
            name = match[1].decode()
            if name.lower() == "unknown":
                return target or "iOS (unknown device, configure E2E_IOS_TARGETED)"
            if target and target.startswith("iOS candidates: "):
                options = target.partition(": ")[2].split(", ")
                matches = [option for option in options if option.lower() == name.lower()]
                if len(matches) == 1:
                    return matches[0]
            elif not target:
                return name
    return target or "iOS (unknown device, configure E2E_IOS_TARGETED)"


def watch(parent, pid, base, device, timeout):
    deadline = time.monotonic() + timeout if timeout else None
    marker = base.with_suffix(".launch-failure")
    running = base.with_suffix(".go")
    cases = LaunchFailures(record=True)
    target = None
    candidates = None
    incomplete = b""
    with base.with_suffix(".log").open("rb") as stream:
        while os.getppid() == parent and parent != 1:
            # The parent removes .go after wait. Drain final output before returning.
            finished = not running.exists()
            data = stream.read(65536)
            lines = (incomplete + data).split(b"\n")
            incomplete = lines.pop()[-4096:]
            for line in lines:
                if (b"-destination" in line or b"Testing started on" in line
                        or line.startswith(b"E2E iOS destination: ")):
                    selected = destination(line)
                    if selected is not None and not line.strip().startswith(b"Testing started on "):
                        candidates = selected if selected.startswith("iOS candidates: ") else None
                    if selected is not None and (not selected or selected != target
                                                 or selected.startswith("iOS candidates: ")):
                        target = selected
                        cases.kinds.clear()
                        cases.streak = 0
                        cases.last_worker = None
                cases.observe(line)
                if cases.streak >= cases.limit:
                    try:
                        worker = cases.device_labels.get(cases.last_worker) if cases.attributed == cases.limit else None
                        fallback = candidates or target
                        label = failure_device(device, fallback, worker)
                        if not device and cases.results_on != {None}:
                            observed = next(iter(cases.results_on)) if len(cases.results_on) == 1 else None
                            if not observed or not observed.isprintable() or observed.lower() == "unknown":
                                label = failure_device(None, fallback, None)
                            elif worker and label != failure_device(None, fallback, None) and (
                                    label.casefold() != observed.casefold()):
                                label = failure_device(None, fallback, None)
                            elif candidates or not target:
                                label = observed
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
