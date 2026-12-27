"""Keep a timed command on its original device reservation."""
import json
import os
from pathlib import Path
import subprocess
import time

import simulators


class Lost(Exception):
    pass


def setting(name, default):
    file = Path(".review/land.conf")
    value = ""
    if file.is_file():
        for line in file.read_text().splitlines():
            if line.lstrip().startswith(name + "="):
                value = line.split("=", 1)[1].split("#", 1)[0].strip().strip("\"'")
    return value or default


def require(condition, reason):
    if not condition:
        raise Lost(reason)


def guard(device, args):
    if args == ["adb", "devices"] or args[:3] == ["xcrun", "simctl", "list"]:
        return None
    platform = "android" if args[0] == "adb" else "ios"
    target = os.environ.get("E2E_IOS_UDID") if platform == "ios" else None
    if target:
        require(target == device, "different reserved simulator")
    if args[0] == "xcrun":
        operation = args[2]
        if operation in ("launch", "spawn"):
            # These commands allow flags ahead of the device.
            address = next((arg for arg in args[3:] if not arg.startswith("-")), None)
        else:
            address = args[3] if len(args) > 3 else None
        require(address == device and device not in ("booted", "all"),
                "command does not address the declared simulator")
    elif args[0] == "xcodebuild" and target:
        from device_time import selected_device
        require(selected_device(args) == device, "different test destination")
    folder = Path(os.environ.get("DEVICE_LOCK_DIR") or
                  setting("DEVICE_LOCK_DIR", f"/tmp/review-devices-{os.getuid()}")).resolve()
    holder = folder / (platform + ".lock") / "holder"
    registry = folder / "simulators.json"
    run = os.environ.get("REVIEW_COMMAND_RUN")
    gate = os.environ.get("REVIEW_COMMAND_GATE")
    if not (run or gate or target) and not holder.exists():
        if platform != "ios" or not registry.exists() or device not in json.loads(registry.read_text()):
            require(setting("E2E_LOCK", "platform") == "off" or not Path(".review/land.conf").is_file(),
                    "no current platform hold")
            return None
    checkout = None

    def snapshot():
        nonlocal checkout
        data = json.loads(holder.read_text())
        now = time.time()
        require(data["until"] > now, "platform reservation expired")
        if data.get("kind") == "simulators":
            require(platform == "ios", "unexpected platform owner")
            entry = json.loads(registry.read_text())[device]
            require(entry.get("boot") and not entry.get("error"), "unverified simulator launch")
            require(entry.get("gate_token") and entry["gate_token"] == data.get("token")
                    and entry.get("run") == run,
                    "simulator reservation changed")
            if run:
                require(simulators.owns_run(run, folder) and
                        entry.get("descriptor") == simulators.descriptor_identity(),
                        "test marker changed")
            else:
                require(entry["until"] > now, "simulator reservation expired")
            owner = entry["owner"]
        else:
            entry = data
            owner = entry["root"]
            if gate:
                require(data["kind"] == "run" and gate == str(data["pid"]) + ":" + data["pid_started"],
                        "test gate changed")
            else:
                require(data["kind"] == "agent" and not run, "platform holder changed")
        require(Path(owner).resolve() == Path.cwd(), "another worktree holds the device")
        if not gate:
            if checkout is None:
                checkout = simulators.checkout_identity(cutoff=time.monotonic_ns() + 5_000_000_000)
            require(entry["checkout"] == checkout, "checkout changed")
            if not run:
                require(entry["session"] == simulators.manual_session(), "session changed")
        return tuple(entry.get(field) for field in
                     ("kind", "pid", "pid_started", "since", "gate_token", "run", "descriptor", "boot"))

    def read():
        try:
            return snapshot()
        except (KeyError, OSError, TypeError, ValueError, AttributeError, subprocess.SubprocessError) as error:
            raise Lost("cannot verify current reservation") from error

    initial = read()
    def check():
        require(initial == read(), "reservation replaced")
    return check
