"""One lease per worktree. The platform lock excludes older and untargeted drivers."""
from datetime import datetime, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import subprocess as sp
import sys
import time
import uuid

home = Path(sys.argv[1]).resolve()
gate = home / "ios.lock"
registry = home / "simulators.json"
root = str(Path.cwd())


# The gate and its harness inherit an open descriptor. No time-based renewal
# can revive the reservation of a previous run of the same copy.
def in_use(name):
    if not name or not re.fullmatch(r"ios\.run\.[A-Za-z0-9]+", name):
        return False
    try:
        with (home / name).open("r") as marker:
            fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return True
    except FileNotFoundError:
        pass
    return False


def guard():
    holder = json.loads((gate / "holder").read_text())
    if not token or holder.get("token") != token:
        raise OSError("iOS platform reservation changed")
    return holder


def sim(*args, timeout=45):
    if args[0] != "list":
        holder = guard()
        holder["until"] = max(holder["until"], int(time.time()) + 240)
        save(gate / "holder", holder)
    return sp.check_output(["xcrun", "simctl", *args], text=True, timeout=timeout).strip()


def inventory(all_devices=False, timeout=45):
    return {d["udid"]: (runtime, d)
            for runtime, devices in json.loads(sim("list", "devices", "-j", timeout=timeout))["devices"].items()
            for d in devices if all_devices or d.get("isAvailable")}


def save(path, data):
    tmp = path.with_name(path.name + ".new")
    tmp.write_text(json.dumps(data))
    tmp.replace(path)


def matches(key, entry, devices):
    if not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", key):
        return False
    runtime, device = devices.get(key, ("", {}))
    return (runtime == entry["runtime"] and device.get("name") == entry["name"]
            and device.get("deviceTypeIdentifier") == entry["model"])


def relinquish(key, entry, devices):
    if not matches(key, entry, devices):
        raise ValueError(f"{key}: identity changed, left untouched")
    if devices[key][1]["state"] != "Shutdown":
        sim("shutdown", key)
    entry.pop("retry", None)
    entry.pop("failures", None)
    entry.pop("error", None)
    entry.pop("run", None)
    entry.pop("owner")
    entry.pop("until")
    entry.pop("since", None)


def reserve(entries, model, runtime, minutes, devices, run):
    project = str(Path(sp.check_output(["git", "rev-parse", "--git-common-dir"],
                                       text=True).strip()).resolve())
    # The lock directory may disappear at reboot. Persist identities, never live leases.
    catalog = Path(project) / "review-simulators.json"
    known = json.loads(catalog.read_text()) if catalog.exists() else {}
    for key, entry in known.items():
        if entry["project"] == project and matches(key, entry, devices):
            entries.setdefault(key, entry)
    free = None
    for key, entry in entries.items():
        same = (entry["project"], entry["model"], entry["runtime"]) == (project, model, runtime)
        if entry.get("owner") == root:
            if entry.get("error"):
                raise ValueError(f"{key}: previous shutdown failed, retry release")
            if not same or not matches(key, entry, devices):
                raise ValueError("release the current simulator before switching")
            free = key
            break
        if same and "owner" not in entry and not entry.get("error") and matches(key, entry, devices):
            if devices[key][1]["state"] == "Shutdown":
                if free is None or entry.get("last_copy") == root:
                    free = key
    if not free:
        name = "QA-" + uuid.uuid4().hex[:12]
        free = sim("create", name, model, runtime)
        entry = dict(name=name, model=model, runtime=runtime, project=project)
        devices = inventory()
        if not matches(free, entry, devices):
            raise ValueError("new simulator identity could not be verified")
        entries[free] = entry
    entry = entries[free]
    entry["last_copy"] = root
    known[free] = {field: entry[field] for field in ("name", "project", "model", "runtime", "last_copy")}
    save(catalog, known)
    entry.setdefault("since", int(time.time()))
    if run:
        entry["run"] = run
    entry.update(owner=root, until=int(time.time()) + minutes * 60)
    save(registry, entries)
    publish(entries)
    return free, devices[free][1]["state"] == "Shutdown"


def publish(entries):
    guard()
    active = [e for e in entries.values() if "owner" in e]
    if active:
        save(gate / "holder", dict(kind="simulators", token=token, who="targeted checks", root=str(home),
                                   since=min(e["since"] for e in active), until=max([int(time.time()), *(e["until"] for e in active)]) + 240))
    else:
        retired = home / ("returned-" + token)
        gate.rename(retired)
        (retired / "holder").unlink()
        retired.rmdir()


def waiting(include_exclusive=False, owners=()):
    """Order live requests by arrival, ignoring cancelled or reused processes."""
    queue = []
    paths = list(home.glob("ios.waiting.*"))
    if include_exclusive:
        paths.extend(home.glob("ios.run-waiting.*"))
    for path in paths:
        try:
            request = json.loads(path.read_text())
            if not include_exclusive and not request.get("simulator"):
                continue
            if request.get("simulator") and request["root"] in owners:
                continue
            pid = int(request["pid"])
            if pid <= 0 or path.suffix != f".{pid}":
                continue
            started = sp.run(["ps", "-o", "lstart=", "-p", str(pid)], text=True,
                             env=dict(os.environ, LC_ALL="C"), capture_output=True).stdout.strip()
            if started and started == request["pid_started"]:
                kind = ("targeted" if request.get("simulator") else
                        "run" if path.name.startswith("ios.run-waiting.") else "manual")
                queue.append((path.stat().st_mtime_ns, pid, request["root"], kind))
        except (OSError, KeyError, TypeError, ValueError):
            continue
    return sorted(queue)


def step(action, args, cutoff=0):
    global token
    run = os.environ.get("REVIEW_RUN_LEASE") if action in ("take", "release") else None
    entries = json.loads(registry.read_text()) if registry.exists() else {}
    if action == "status":
        owners = {e["owner"] for e in entries.values() if "owner" in e}
        position = 0
        for since, pid, owner, kind in waiting(include_exclusive=True):
            if kind == "targeted" and owner in owners:
                label = "renewal outside queue"
            else:
                position += 1
                label = f"waiting #{position}"
            elapsed = max(0, (time.time_ns() - since) // 1_000_000_000)
            print(f"ios: {label} {owner} ({kind}, {elapsed}s, pid {pid})")
        for key, e in entries.items():
            until = datetime.fromtimestamp(e["until"], timezone.utc).isoformat() if "until" in e else ""
            print(key, e["model"], e["runtime"], e.get("owner", "idle"), until, e.get("error", ""))
        return 0
    holder = gate / "holder"
    if gate.exists():
        if not holder.exists() or json.loads(holder.read_text()).get("kind") != "simulators":
            return 75 if action == "take" else 3
        token = json.loads(holder.read_text()).get("token")
        guard()
    elif action != "take":
        return 3
    else:
        try:
            gate.mkdir()
        except FileExistsError:
            return 75
        token = uuid.uuid4().hex
        save(holder, dict(kind="simulators", token=token, until=int(time.time()) + 240))
    try:
        released = False
        failed = False
        for key, e in list(entries.items()):
            if "owner" not in e:
                continue
            mine = action == "release" and e["owner"] == root and e.get("run") == run
            if action == "release" and not mine:
                continue
            if e.get("run") and in_use(e["run"]):
                if mine:
                    failed = True
                continue
            expiry = 0 if e.get("run") else e["until"]
            if mine or max(expiry, e.get("retry", 0)) <= time.time():
                try:
                    devices = inventory()
                    if not matches(key, e, devices):
                        print(f"{key}: no longer matches, left untouched", file=sys.stderr)
                        del entries[key]
                    else:
                        relinquish(key, e, devices)
                except (OSError, sp.SubprocessError) as error:
                    failed |= mine
                    e["until"] = 0
                    e["failures"] = e.get("failures", 0) + 1
                    e["retry"] = time.time() + min(60, 2 ** min(e["failures"], 6))
                    e["error"] = str(error)
                    save(registry, entries)
                    continue
                released |= mine
                save(registry, entries)
        if action == "release":
            return 1 if failed else (0 if released else 3)
        if action == "watch":
            return 0 if any("owner" in e for e in entries.values()) else 3
        model, runtime, minutes = args[:3]
        ticket = Path(args[3]) if len(args) == 4 else None
        if not (re.fullmatch(r"com\.apple\.CoreSimulator\.SimDeviceType\.[\w.-]+", model)
                and re.fullmatch(r"com\.apple\.CoreSimulator\.SimRuntime\.iOS-\d+[\w.-]*", runtime)
                and 1 <= int(minutes) <= 1440):
            raise ValueError("expected an iOS model identifier, runtime identifier and 1–1440 minutes")
        owners = [e["owner"] for e in entries.values() if "owner" in e]
        slots = int(os.environ.get("REVIEW_IOS_SLOTS", "2"))
        if slots < 1:
            raise ValueError("REVIEW_IOS_SLOTS must be positive")
        if any(e.get("owner") == root and e.get("run") != run for e in entries.values()):
            return 75
        if run and not in_use(run):
            return 143
        if root not in owners:
            if len(owners) >= slots:
                return 75
            # A renewal never queues behind someone waiting for its own slot.
            # Let an older manual exclusive waiter drain the pool before a new take.
            queue = waiting(include_exclusive=True, owners=owners)
            if queue and queue[0][1] != os.getppid():
                return 75
        # Outside leases consume capacity but do not grant any control of a device.
        remaining = (cutoff - time.monotonic_ns()) / 1e9 if cutoff else 45
        if remaining <= 0:
            return 75
        try:
            raw = inventory(all_devices=True, timeout=min(remaining, 45))
        except sp.TimeoutExpired:
            if cutoff and time.monotonic_ns() >= cutoff:
                return 75
            raise
        if cutoff and time.monotonic_ns() >= cutoff:
            return 75
        devices = {k: v for k, v in raw.items() if v[1].get("isAvailable")}
        running = {k for k, (rt, d) in raw.items()
                   if rt.startswith("com.apple.CoreSimulator.SimRuntime.iOS-")
                   and d["state"] != "Shutdown"}
        reserved = {k for k, e in entries.items() if "owner" in e}
        mine = next((k for k in reserved if entries[k]["owner"] == root), None)
        if mine not in running and len(running | (reserved - {mine})) >= slots:
            return 75
        if ticket and not ticket.exists():
            return 143
        key, boot = reserve(entries, model, runtime, int(minutes), devices, run)
        sp.Popen([sys.executable, __file__, str(home), "watch"], cwd=home, start_new_session=True, close_fds=True,
                 stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        if boot:
            if ticket and not ticket.exists():
                return 143
            sim("boot", key)
        print(key)
        return 0
    finally:
        publish(entries)


def exclusive(platform, record, mode):
    """Expire a legacy manual lease only while its original holder still owns the gate."""
    path = home / (platform + ".lock") / "holder"
    record = Path(record)
    taking = home / (platform + ".lock.taking")
    initial = json.loads(path.read_text())
    owner = initial["root"]
    inherited = initial.get("inherited") if initial.get("kind") == "run" else None
    if mode == "finish" and (not inherited or initial.get("pid") != os.getppid()):
        return 3
    if initial.get("kind") != "agent" and not (inherited and mode in ("finish", "handoff")):
        return 3
    if mode != "handoff" and Path(owner).resolve() != Path(root):
        return 3

    def current():
        if not record.is_file() or not path.is_file():
            return False
        held = json.loads(path.read_text())
        return all(held.get(k) == initial.get(k) for k in ("kind", "root", "pid", "pid_started", "since"))

    if mode == "watch":
        while current() and json.loads(path.read_text())["until"] >= time.time():
            time.sleep(2)
    if not current():
        return 3
    try:
        taking.mkdir()
    except FileExistsError:
        return 1
    try:
        if not current():
            return 3
        if mode == "watch" and json.loads(path.read_text())["until"] >= time.time():
            return 3
        data = json.loads(record.read_text())
        if data["root"] != owner or data.get("lease") != (inherited or {
                k: initial.get(k) for k in ("pid", "pid_started", "since")}):
            return 3
        if mode == "handoff" and json.loads(path.read_text())["until"] >= time.time():
            return 3
        for key in list(data["devices"]):
            if platform == "ios":
                if not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", key):
                    return 1
                item = inventory().get(key)
                if not item:
                    return 1
                if item[1]["state"] != "Shutdown":
                    sp.run(["xcrun", "simctl", "shutdown", key], timeout=30, check=True)
            elif re.fullmatch(r"emulator-[0-9]+", key):
                sp.run(["adb", "-s", key, "emu", "kill"], timeout=15, check=True)
            else:
                return 1
            data["devices"].remove(key)
            save(record, data)
        record.unlink()
        return 0
    finally:
        taking.rmdir()


def main(action, *args):
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if home.stat().st_uid != os.getuid() or home.stat().st_mode & 0o022:
        raise ValueError("device lock directory must be private")
    if action == "turn":
        queue = waiting(include_exclusive=True)
        return 0 if queue and queue[0][1] == int(args[0]) else 75
    if action == "exclusive":
        return exclusive(*args)
    if action == "take":
        if len(args) in (4, 5):
            deadline = int(args[3])
            args = args[:3] + args[4:]
        else:
            deadline = 0
    if action == "watch":
        watcher = (home / "watcher").open("a")
        try:
            fcntl.flock(watcher, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return 0
    while True:
        with (home / "scheduler").open("a") as mutex:
            if action == "take":
                try:
                    fcntl.flock(mutex, fcntl.LOCK_EX | fcntl.LOCK_NB)
                except BlockingIOError:
                    return 75
                if deadline and time.monotonic_ns() >= deadline:
                    return 75
            else:
                fcntl.flock(mutex, fcntl.LOCK_EX)
            code = step(action, args, deadline if action == "take" else 0)
            if action == "watch" and code:
                watcher.close()
        if action == "watch" and not code:
            time.sleep(3)
        else:
            return code


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[2:]))
    except (ValueError, KeyError, OSError, sp.SubprocessError) as error:
        sys.exit(f"simulator check: {error}")
