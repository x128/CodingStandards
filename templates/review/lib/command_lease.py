"""Keep a timed command on its original device reservation."""
import fcntl
import json
import os
from pathlib import Path
import select
import subprocess
import time

import simulators


class Lost(Exception):
    pass


def project_root():
    here = Path.cwd()
    owner = os.getenv("REVIEW_COMMAND_ROOT")
    managed = os.getenv("REVIEW_COMMAND_GATE") or os.getenv("REVIEW_COMMAND_RUN")
    if owner and managed:
        root = Path(owner).resolve()
        require(here.is_relative_to(root), "command outside the holding project")
        # A harness may enter registered submodules. An unrelated repository
        # under the same directory must not inherit the parent's reservation.
        current = next((p for p in (here, *here.parents) if p == root or (p / ".git").exists()), root)
        deadline = time.monotonic() + 3
        while current != root:
            remaining = deadline - time.monotonic()
            require(remaining > 0, "submodule lookup timed out")
            try:
                parent = subprocess.check_output(
                    ["git", "-C", str(current), "rev-parse", "--show-superproject-working-tree"],
                    text=True, timeout=remaining).rstrip("\n")
            except subprocess.SubprocessError as error:
                raise Lost("cannot verify parent project") from error
            require(parent and Path(parent) in current.parents and Path(parent).is_relative_to(root),
                    "another worktree holds the device")
            current = Path(parent)
        return root
    for folder in (here, *here.parents):
        if (folder / ".review/land.conf").is_file() or (folder / ".git").exists():
            return folder
    return here


def setting(file, name, default):
    value = ""
    if file.is_file():
        for line in file.read_text().splitlines():
            if line.lstrip().startswith(name + "="):
                value = line.split("=", 1)[1].split("#", 1)[0].strip().strip("\"'")
    return value or default


def require(condition, reason):
    if not condition:
        raise Lost(reason)


def exit_notice(pid, resources):
    """Observe exit without reaping the child or allowing its PID to be reused."""
    if hasattr(select, "kqueue"):
        queue = select.kqueue()
        resources.callback(queue.close)
        event = select.kevent(pid, filter=select.KQ_FILTER_PROC, flags=select.KQ_EV_ADD,
                              fflags=select.KQ_NOTE_EXIT)
        try:
            queue.control([event], 0, 0)
        except ProcessLookupError:
            return lambda timeout=0: True
        done = False

        def exited(timeout=0):
            nonlocal done
            done = done or bool(queue.control(None, 1, timeout))
            return done
        return exited
    if hasattr(os, "pidfd_open"):
        fd = os.pidfd_open(pid)
        resources.callback(os.close, fd)
        return lambda timeout=0: bool(select.select([fd], [], [], timeout)[0])
    raise Lost("cannot monitor process exit")


def watch_process(pid, started, resources):
    """Check the start time once. Observe exit without polling ps for every output line."""
    require(isinstance(pid, int) and pid > 1 and started, "missing owner process")
    exited = exit_notice(pid, resources)

    def alive():
        return not exited()

    actual = subprocess.check_output(["ps", "-o", "lstart=", "-p", str(pid)], text=True,
                                     env=dict(os.environ, LC_ALL="C"), timeout=3).strip()
    require(actual == started and alive(), "owner process changed")
    return alive


def simctl_address(operation, arguments):
    """Distinguish option operands from the simulator and the app's own options."""
    require(operation not in ("pair", "unpair", "pair_activate", "clone", "create"),
            "command needs more than a single device reservation")
    if operation in ("erase", "shutdown", "delete"):
        require(len(arguments) == 1, "expected exactly one simulator")
    words = iter(arguments)
    if operation in ("launch", "spawn"):
        for word in words:
            if word == "--":
                break
            if not word.startswith("-"):
                return word
            flag, separator, value = word.partition("=")
            if flag in ("--stdout", "--stderr", "--arch"):
                if not separator:
                    value = next(words, None)
                require(value and not value.startswith("-"), "missing simulator option value")
            else:
                require(word in ("--console", "--console-pty", "--wait-for-debugger",
                                 "--terminate-running-process", "--standalone", "-w"),
                        "cannot determine simulator after unknown option")
    return next(words, None)


def owns_command(run, folder):
    """The harness may inherit the attempt lock instead of the coordinator lock."""
    attempt = os.environ.get("E2E_ATTEMPT")
    if not attempt:
        return simulators.owns_run(run, folder)
    if attempt != run + ".group" or not simulators.in_use(run, folder):
        return False
    record = folder / attempt
    # Match the locked open file, not just a reusable group name. The caller
    # checks the inherited position against the original registry entry too.
    with record.open() as probe:
        info = os.fstat(probe.fileno())
        if not os.path.samestat(info, os.fstat(9)) or not os.path.samestat(info, record.lstat()):
            return False
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return json.load(probe).get("attempt") is True
        return False


def guard(device, args, resources=None):
    if args == ["adb", "devices"] or args[:3] == ["xcrun", "simctl", "list"]:
        return None
    platform = "android" if args[0] == "adb" else "ios"
    target = os.environ.get("E2E_IOS_UDID") if platform == "ios" else None
    if target:
        require(target == device, "different reserved simulator")
    if args[0] == "xcrun":
        operation = args[2]
        address = simctl_address(operation, args[3:])
        require(address == device and device not in ("booted", "all"),
                "command does not address the declared simulator")
    root = project_root()
    config = root / ".review/land.conf"
    place = os.environ.get("DEVICE_LOCK_DIR") or setting(
        config, "DEVICE_LOCK_DIR", f"/tmp/review-devices-{os.getuid()}")
    folder = (root / place).resolve()
    holder = folder / (platform + ".lock") / "holder"
    registry = folder / "simulators.json"
    run = os.environ.get("REVIEW_COMMAND_RUN")
    gate = os.environ.get("REVIEW_COMMAND_GATE")
    require(not (gate and run), "ambiguous reservation")
    dedicated = setting(config, "E2E_LOCK", "platform") == "off"
    entries = json.loads(registry.read_text()) if platform == "ios" and registry.exists() else {}
    require(isinstance(entries, dict), "invalid simulator registry")
    registered = device in entries
    managed = target or gate or run or registered or (not dedicated and holder.exists())
    if not managed and entries:
        # Dedicated projects can use unrelated devices, but a display name is
        # not proof that the selected simulator is outside the shared pool.
        for udid, entry in entries.items():
            require(isinstance(entry, dict), "invalid simulator entry")
            require(device.casefold() not in (udid.casefold(), str(entry.get("name", "")).casefold()),
                    "use the reserved simulator UDID")
    if args[0] == "xcodebuild":
        specs = {args[i+1] if i+1 < len(args) else "" for i, flag in enumerate(args)
                 if flag == "-destination"}
        require(len(specs) == 1, "reservation needs a single destination")
        selectors = []
        for part in next(iter(specs)).split(","):
            key, _, value = part.partition("=")
            if key.strip().casefold() in ("id", "name"):
                selectors.append((key.strip(), value.strip()))
        require(len(selectors) == 1, "ambiguous test destination")
        require(selectors[0][1] == device, "different test destination")
        if managed:
            require(selectors[0][0] == "id", "use id= for a reserved destination")
    if not managed:
        require(dedicated, "no current platform hold")
        return None
    checkout = session = alive = None

    def git_pointer():
        marker = root / ".git"
        if marker.is_file():
            return (marker.resolve(), marker.read_bytes())
        return marker.resolve()

    pointer = git_pointer()
    def snapshot():
        nonlocal checkout, session, alive
        require(git_pointer() == pointer, "worktree git directory changed")
        data = json.loads(holder.read_text())
        now = time.time()
        require(data["until"] > now, "platform reservation expired")
        if data.get("kind") == "simulators":
            require(platform == "ios" and not gate, "unexpected platform owner")
            entry = json.loads(registry.read_text())[device]
            require(entry.get("boot") and not entry.get("error"), "unverified simulator launch")
            require(entry.get("gate_token") and entry["gate_token"] == data.get("token")
                    and entry.get("run") == run,
                    "simulator reservation changed")
            if run:
                require(owns_command(run, folder) and entry.get("descriptor")
                        and entry["descriptor"] == simulators.descriptor_identity(),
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
                if alive is None:
                    alive = watch_process(data["pid"], data["pid_started"], resources)
            else:
                require(data["kind"] == "agent" and not run, "platform holder changed")
        require(Path(owner).resolve() == root, "another worktree holds the device")
        if not gate:
            if checkout is None:
                checkout = simulators.checkout_identity(owner=root, cutoff=time.monotonic_ns() + 5_000_000_000)
            info = Path(checkout[0]).stat()
            require(entry["checkout"] == checkout and checkout[1:] == [info.st_dev, info.st_ino],
                    "checkout changed")
            if not run:
                if session is None:
                    session = simulators.manual_session(os.getppid())
                    if isinstance(session, list):
                        alive = watch_process(*session, resources)
                require(entry["session"] == session, "session changed")
        require(alive is None or alive(), "owner process ended")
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
