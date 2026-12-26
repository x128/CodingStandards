#!/usr/bin/env python3
"""Measure macOS CPU availability and swap activity over a real sampling interval."""
import argparse
import math
import os
import re
import subprocess
import sys
import time


def sample(timeout):
    result = subprocess.run(
        ["/usr/bin/top", "-l", "2", "-s", "2", "-n", "5", "-stats", "pid,command,cpu",
         "-o", "cpu"], capture_output=True, timeout=timeout, text=True, errors="replace",
        env=dict(os.environ, LC_ALL="C"), check=True)
    return parse(result.stdout)


def parse(text):
    frames = re.split(r"^CPU usage:", text, flags=re.M)
    if len(frames) != 3:
        raise ValueError("two CPU samples required")
    frame = frames[-1]
    idle = re.search(r"([0-9.]+)% idle", frame.splitlines()[0])
    swap = re.search(r"^VM:.*?\((\d+)\) swapins\b", frame, re.M)
    if not idle or not swap or not 0 <= float(idle[1]) <= 100:
        raise ValueError("missing CPU or swap-in measurement")
    rows = frame.partition("%CPU")[2].strip()
    return float(idle[1]), int(swap[1]), rows


def check(minimum, wait, measure=sample, clock=time.monotonic):
    deadline = clock() + wait if wait else None
    consumers = ""
    if deadline:
        # A short deadline may expire before top produces a complete second sample.
        try:
            snapshot = subprocess.run(
                ["/bin/ps", "-A", "-o", "pid=,pcpu=,comm="], text=True, errors="replace",
                capture_output=True, check=True, timeout=min(1, wait / 4))
            rows = [line.split(None, 2) for line in snapshot.stdout.splitlines()]
            consumers = "\n".join(f"{pid} {os.path.basename(name)} {cpu}"
                                  for pid, cpu, name in sorted(
                                      rows, key=lambda row: float(row[1]), reverse=True)[:5])
        except (OSError, ValueError, IndexError, subprocess.SubprocessError):
            pass
    while True:
        remaining = deadline - clock() if deadline else 15
        if remaining <= 0:
            break
        try:
            idle, swap, rows = measure(min(remaining, 15))
            consumers = rows or consumers
        except subprocess.TimeoutExpired:
            if deadline and remaining <= 15:
                break
            raise
        print(f"idle {idle:g}%, swap-ins {swap} during sample", flush=True)
        if deadline and clock() >= deadline:
            break
        if minimum is None:
            return 0
        if idle >= minimum and swap == 0:
            print("ready")
            return 0
        if not deadline:
            print("busy")
            return 1
    print("wait expired. Highest CPU usage (PID, command, %CPU):", file=sys.stderr)
    print(consumers or "no complete sample available", file=sys.stderr)
    return 75


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--idle", type=float, help="minimum idle percent, with no swap-ins")
    parser.add_argument("--wait", type=float, help="deadline in seconds, requires --idle")
    args = parser.parse_args()
    if args.idle is not None and not 0 <= args.idle <= 100:
        parser.error("--idle must be between 0 and 100")
    if args.wait is not None and (not math.isfinite(args.wait) or args.wait <= 0 or args.idle is None):
        parser.error("--wait requires positive finite seconds and --idle")
    try:
        return check(args.idle, args.wait)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        print(f"measurement unavailable: {error}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    sys.exit(main())
