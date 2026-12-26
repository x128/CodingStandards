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
    # A new command always ends the previous streak, even without a device name.
    return selected_device(args) or ""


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


def failure_device(device, target, cases):
    observed = cases.destination
    if device:
        return observed or device
    if observed and not (target or "").startswith("iOS candidates: "):
        return observed
    if observed and target.startswith("iOS candidates: "):
        options = target.partition(": ")[2].split(", ")
        matches = [item for item in options if item.casefold() == observed.casefold()]
        if len(matches) == 1:
            return matches[0]
        if not matches and observed.casefold() in cases.named_results:
            return observed
    return target or "iOS (unknown device, configure E2E_IOS_TARGETED)"


def watch(parent, pid, base, device, timeout):
    deadline = time.monotonic() + timeout if timeout else None
    marker = base.with_suffix(".launch-failure")
    running = base.with_suffix(".go")
    cases = LaunchFailures(record=True)
    target = None
    banners = {}
    candidates = None
    single = None
    incomplete = b""
    with base.with_suffix(".log").open("rb") as stream:
        while os.getppid() == parent and parent != 1:
            # The parent removes .go after wait. Drain final output before returning.
            finished = not running.exists()
            data = stream.read(65536)
            lines = (incomplete + data).split(b"\n")
            incomplete = lines.pop()[-4096:]
            if finished and not data and incomplete:
                lines.append(incomplete)
            for line in lines:
                selected = destination(line)
                if selected is not None:
                    if line.strip().startswith(b"Testing started on "):
                        banners.setdefault(selected.casefold(), selected)
                        # Another worker can start while a test is in flight. Only
                        # unattributed failures cannot be carried across that boundary.
                        if selected != target and not (device or single):
                            cases.counts.pop(None, None)
                            cases.kinds = {key: value for key, value in cases.kinds.items()
                                           if key[1] or value is None}
                    else:
                        banners.clear()
                        candidates = selected if selected.startswith("iOS candidates: ") else None
                        single = None if candidates else selected
                        cases.kinds.clear()
                        cases.streak = 0
                        cases.counts.clear()
                        cases.named_results.clear()
                    target = selected
                cases.observe(line, held=device or single)
                if cases.streak >= cases.limit:
                    try:
                        source = candidates or (single if cases.destination else target)
                        label = failure_device(device, source, cases)
                        if len(banners) > 1 and not (cases.destination or candidates):
                            label = "iOS candidates: " + ", ".join(banners.values())
                        if (not device and single and len(banners) == 1 and target
                                and single != target and label == single):
                            label = f"requested {single}, started on {target}"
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
