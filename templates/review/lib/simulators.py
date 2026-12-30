"""One lease per worktree. The platform lock excludes older and untargeted drivers."""
from contextlib import contextmanager
from datetime import datetime, timezone
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import subprocess as sp
import sys
import time
import uuid

from device_time import seconds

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


def harness_alive(entry):
    group = entry.get("harness_group")
    if not isinstance(group, int) or group <= 1:
        return False
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def descriptor_identity():
    # The read-only marker is never read through fd 9. Its position belongs to the
    # open file description shared by the gate and its children. Reopening starts at zero.
    position = os.lseek(9, 0, os.SEEK_CUR)
    return hashlib.sha256(str(position).encode()).hexdigest() if position else None


def gate_alive():
    # The waiting helper inherits the gate's descriptor and can outlive its parent.
    pid = os.environ.get("REVIEW_GATE_PID")
    if not pid:
        return True
    try:
        if int(pid) <= 1:
            return False
        os.kill(int(pid), 0)
        return True
    except (ValueError, OverflowError, OSError):
        return False


def owns_run(name):
    """Only the gate's locked description on fd 9 may control its launch."""
    try:
        if not gate_alive() or not in_use(name) or not os.path.samestat(os.fstat(9), (home / name).stat()):
            return False
        fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return descriptor_identity() is not None
    except OSError:
        return False


def guard():
    holder = json.loads((gate / "holder").read_text())
    if (not token or holder.get("token") != token or holder.get("kind") != "simulators"
            or holder["until"] <= time.time()):
        raise OSError("iOS platform reservation changed")
    return holder


class LeaseEnded(ValueError):
    pass


def require_current(until, run):
    active = not run or owns_run(run)
    now = time.time()
    if not active or (until is not None and now >= until):
        raise LeaseEnded("the lease ended during device verification")
    return now


def command_limit(default):
    return seconds("DEVICE_COMMAND_TIMEOUT", default)


def admission_limit(cutoff, limit=None):
    if not cutoff:
        return limit
    remaining = (cutoff - time.monotonic_ns()) / 1e9
    if remaining <= 0:
        raise sp.TimeoutExpired("device queue", 0)
    return min(limit, remaining) if limit is not None else remaining


def sim(*args, timeout=None, until=None, run=None, **options):
    limit = command_limit(120 if args[0] == "boot" else 45)
    if timeout is not None:
        limit = min(limit, timeout)
    if args[0] != "list":
        holder = guard()
        holder["until"] = max(holder["until"], int(time.time()) + 240)
        save(gate / "holder", holder)
    require_current(until, run)
    return sp.check_output(["xcrun", "simctl", *args], text=True, timeout=limit, **options).strip()


def inventory(all_devices=False, timeout=None):
    return {d["udid"]: (runtime, d)
            for runtime, devices in json.loads(sim("list", "devices", "-j", timeout=timeout))["devices"].items()
            for d in devices if all_devices or d.get("isAvailable")}


@contextmanager
def inspecting(device, operation):
    # Discovery commands address the whole host. Keep their intended target in the error.
    try:
        yield
    except sp.TimeoutExpired as error:
        raise sp.TimeoutExpired(f"{device}: {operation}", error.timeout) from error


def device_inventory(key, all_devices=False):
    with inspecting(key, "simctl list devices"):
        return inventory(all_devices)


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


def verify_reservation(key, entry):
    guard()
    if json.loads(registry.read_text()).get(key) != entry:
        raise LeaseEnded(f"{key}: reservation changed during device discovery")


class CapacityBusy(ValueError):
    pass


def slot_limit():
    slots = int(os.environ.get("REVIEW_IOS_SLOTS", "2"))
    if slots < 1:
        raise ValueError("REVIEW_IOS_SLOTS must be positive")
    return slots


def has_capacity(inventory, entries, slots, mine=None):
    running, reserved = occupancy(inventory, entries)
    return mine in running or len(running | (reserved - {mine})) < slots


def verify_target(key, entry):
    # A targeted reservation must not overrule another session's launch.
    if disputed_launch("ios", None, key):
        raise OSError(f"{key}: competing launch record, left untouched")
    verify_reservation(key, entry)


def same_ios_launch(expected, current):
    if not current:
        return False
    if not isinstance(expected, list) or len(expected) != 5:
        raise OSError("incomplete saved simulator identity")
    if expected[:4] == current[:4] and type(expected[4]) is not type(current[4]):
        # A boot date and the process start fields are different clocks.
        # Neither confirms nor disproves the launch recorded by the other.
        raise OSError("waiting for comparable simulator boot evidence")
    return expected == current


def cleanup_identity(device, cutoff=0):
    # Missing boot metadata is not evidence that the simulator restarted.
    # Preserve the claim until the driver can identify the live process.
    identity = ios_identity(device, cutoff)
    if not identity and device[1]["state"] != "Shutdown":
        raise OSError("waiting for a verifiable simulator identity")
    return identity


def relinquish(key, entry, devices, until=None, run=None, cutoff=0):
    if not matches(key, entry, devices):
        raise ValueError(f"{key}: identity changed, left untouched")
    if devices[key][1]["state"] != "Shutdown":
        expected = entry.get("boot") or entry.get("expected")
        if not expected and entry.get("starting"):
            # Both inventory reads after boot failed. The saved nonce
            # must still match the running device before stopping it.
            expected = ios_identity(devices[key], cutoff, tag=entry["starting"])
            if not expected:
                raise OSError("waiting for a verifiable boot identity")
        current = None
        if expected:
            try:
                current = cleanup_identity(devices[key], cutoff)
            except sp.CalledProcessError:
                # A missing tag and a transient driver error share an exit
                # code. Keep the reservation on uncertainty for a later retry.
                verify_reservation(key, entry)
                latest = inventory(timeout=admission_limit(cutoff, 5)).get(key)
                if latest is None:
                    raise
                observed = ios_identity(latest, cutoff, tag=expected[3])
                if observed is None and latest[1]["state"] != "Shutdown":
                    raise
                if same_ios_launch(expected, observed):
                    current = cleanup_identity(latest, cutoff)
        verify_target(key, entry)
        if expected and same_ios_launch(expected, current):
            sim("shutdown", key, timeout=admission_limit(cutoff), until=until, run=run)
        else:
            print(f"{key}: launch changed, left untouched", file=sys.stderr)
    entry.pop("boot", None)
    entry.pop("starting", None)
    entry.pop("expected", None)
    entry.pop("retry", None)
    entry.pop("failures", None)
    entry.pop("error", None)
    entry.pop("run", None)
    entry.pop("harness_group", None)
    entry.pop("descriptor", None)
    entry.pop("session", None)
    entry.pop("gate_token", None)
    entry.pop("owner")
    entry.pop("until")
    entry.pop("since", None)


def reserve(entries, model, runtime, minutes, devices, run, ticket, session):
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
            if entry.get("starting"):
                return None, False
            if not same_checkout(entry):
                raise ValueError("the lease belongs to a previous checkout at this path")
            if entry.get("error"):
                raise ValueError(f"{key}: previous shutdown failed, retry release")
            if not same or not matches(key, entry, devices):
                raise ValueError("release the current simulator before switching")
            if devices[key][1]["state"] != "Shutdown" and (
                    not entry.get("boot") or entry["boot"] != ios_identity(devices[key])):
                raise ValueError("simulator launch changed, release before taking again")
            free = key
            break
        if same and "owner" not in entry and not entry.get("error") and matches(key, entry, devices):
            if devices[key][1]["state"] == "Shutdown":
                if free is None or entry.get("last_copy") == root:
                    free = key
    if not free:
        name = "QA-" + uuid.uuid4().hex[:12]
        free = sim("create", name, model, runtime, run=run)
        entry = dict(name=name, model=model, runtime=runtime, project=project)
        devices = device_inventory(free)
        if not matches(free, entry, devices):
            raise ValueError("new simulator identity could not be verified")
        if devices[free][1]["state"] != "Shutdown":
            raise LeaseEnded("new simulator already started outside this reservation")
        entries[free] = entry
    entry = entries[free]
    entry["last_copy"] = root
    known[free] = {field: entry[field] for field in ("name", "project", "model", "runtime", "last_copy")}
    save(catalog, known)
    checkout = checkout_identity()
    now = int(require_current(entry.get("until") if "owner" in entry else None, run))
    if ticket and not current_request(ticket):
        return None, False
    entry.setdefault("since", now)
    if run:
        entry["run"] = run
        entry["descriptor"] = descriptor_identity()
    else:
        entry["session"] = session
    until = max(entry.get("until", 0), now + minutes * 60)
    entry.update(owner=root, checkout=checkout, gate_token=token, until=until)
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


def caller_alive(request, cutoff=0):
    if request.get("session") is None:
        return True
    caller = request.get("caller")
    if not isinstance(caller, list) or len(caller) != 2:
        return False
    pid, stamp = caller
    if not isinstance(pid, int) or pid <= 1 or not stamp:
        return False
    result = sp.run(["ps", "-o", "lstart=", "-p", str(pid)], text=True,
                    env=dict(os.environ, LC_ALL="C"), capture_output=True, timeout=admission_limit(cutoff, 5))
    return result.returncode == 0 and result.stdout.strip() == stamp


def waiting(include_exclusive=False, owners=(), cutoff=0, uncertain=None):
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
                             env=dict(os.environ, LC_ALL="C"), timeout=admission_limit(cutoff, 10),
                             capture_output=True).stdout.strip()
            if started and started == request["pid_started"] and caller_alive(request, cutoff):
                kind = ("targeted" if request.get("simulator") else
                        "run" if path.name.startswith("ios.run-waiting.") else "manual")
                queue.append((path.stat().st_mtime_ns, pid, request["root"], kind))
        except (sp.TimeoutExpired, OSError) as error:
            if uncertain is not None:
                uncertain.append(path.name)
            elif isinstance(error, sp.TimeoutExpired):
                raise
        except (KeyError, TypeError, ValueError):
            continue
    return sorted(queue)


def ensure_watcher():
    # The scheduler lock keeps the watcher from exiting between this probe and reserve.
    with (home / "watcher").open("a") as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        fcntl.flock(probe, fcntl.LOCK_UN)
        # A session leader is still a descendant. Finish the short-lived
        # parent before reserving anything so stop.sh cannot also stop the
        # shared watcher when it stops this run and its launch worker.
        sp.run([sys.executable, __file__, str(home), "start-watcher"], cwd=home,
               stdin=sp.DEVNULL, check=True, timeout=10)
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            try:
                fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            fcntl.flock(probe, fcntl.LOCK_UN)
            time.sleep(.05)
        raise CapacityBusy("cleanup watcher did not start")


def report_timeout(device, error):
    command = error.cmd
    if isinstance(command, str):
        operation = command
    elif command[:2] == ["xcrun", "simctl"]:
        operation = "simctl " + command[2]
    else:
        operation = command[0]
    print(f"ios {device}: {operation} timed out after {error.timeout:g}s", file=sys.stderr)


def admission_timeout(device, error):
    report_timeout(device, error)
    return 75


def occupancy(raw, entries):
    running = {k for k, (rt, d) in raw.items()
               if rt.startswith("com.apple.CoreSimulator.SimRuntime.iOS-")
               and d["state"] != "Shutdown"}
    return running, {k for k, e in entries.items() if "owner" in e}


def read_snapshot(path):
    try:
        return json.loads(path.read_text())
    except FileNotFoundError:
        return {}


def reservations():
    # Exclusive holders can be midway through writing their record.
    try:
        holder = read_snapshot(gate / "holder")
        entries = read_snapshot(registry)
    except (OSError, ValueError):
        return None
    if not isinstance(holder, dict) or not isinstance(entries, dict):
        return None
    # A partial entry cannot establish availability. Keep the queue readable.
    for entry in entries.values():
        if not isinstance(entry, dict):
            return None
        fields = ("model", "runtime")
        if "owner" in entry or "gate_token" in entry:
            fields += ("owner", "gate_token")
        if any(not isinstance(entry.get(k), str) or not entry[k] for k in fields):
            return None
        if "until" in entry:
            if type(entry["until"]) not in (int, float):
                return None
            try:
                datetime.fromtimestamp(entry["until"], timezone.utc)
            except (ValueError, OverflowError, OSError):
                return None
    current = None
    if holder.get("kind") == "simulators":
        current = holder.get("token")
        if not isinstance(current, str) or not current:
            return None
    return {k: e for k, e in entries.items()
            if "owner" not in e or (current and e.get("gate_token") == current)}


def registry_generation():
    try:
        info = registry.stat()
        return info.st_ino, info.st_mtime_ns
    except FileNotFoundError:
        return ()
    except OSError:
        return None


def status(cutoff):
    # The registry is replaced atomically. Do not hold admission during discovery
    # or queue a read behind a boot. Discard counts if reservations changed.
    generation = registry_generation()
    before = reservations()
    try:
        slots = int(os.environ.get("REVIEW_IOS_SLOTS", "2"))
    except ValueError:
        slots = 0
    try:
        # Reserve half the observation budget for identifying live waiters.
        raw = inventory(all_devices=True, timeout=admission_limit(cutoff) / 2)
        running, reserved = occupancy(raw, before or {})
        known = slots > 0
    except (AttributeError, ValueError, KeyError, TypeError, OSError, sp.SubprocessError):
        known = False
    uncertain = []
    queue = waiting(include_exclusive=True, cutoff=cutoff, uncertain=uncertain)
    if uncertain:
        print(f"ios: queue positions unavailable; unverified requests: {len(uncertain)}")
    snapshot = reservations()
    stable = generation is not None and generation == registry_generation() and before == snapshot
    entries = snapshot or {}
    owners = {e["owner"] for e in entries.values() if "owner" in e}
    slot = 0
    for position, (since, pid, owner, kind) in enumerate(queue, 1):
        label = f"waiting #{position} by arrival, not a grant"
        if uncertain:
            label = "waiting, position unknown"
        elif not stable or snapshot is None:
            label += "; slot order unknown"
        elif kind == "targeted" and owner in owners:
            label += "; path matches a reservation, checkout and run unverified"
        else:
            slot += 1
            if kind == "targeted":
                label += f"; new-slot position #{slot}"
        elapsed = max(0, (time.time_ns() - since) // 1_000_000_000)
        print(f"ios: {label} {owner} ({kind}, {elapsed}s, pid {pid})")
    for key, e in entries.items():
        until = datetime.fromtimestamp(e["until"], timezone.utc).isoformat() if "until" in e else ""
        if until and e["until"] <= time.time():
            until += " (deadline passed, still reserved pending cleanup)"
        print(key, e["model"], e["runtime"], e.get("owner", "no targeted lease"),
              until, e.get("error", ""))
    if slots > 0 and (not known or not stable or snapshot is None):
        print(f"ios: configured limit {slots}")
    if snapshot is None or before is None:
        print("ios: reservation data incomplete. Capacity unknown; continue independent work.")
        return
    if not stable:
        print("ios: reservations changed. Capacity unknown; continue independent work.")
        return
    if not known:
        print("ios: capacity unknown; check simctl and REVIEW_IOS_SLOTS. Continue independent work.")
        return
    used = len(running | reserved)
    print(f"ios: {used} occupied, limit {slots}; {len(reserved)} reserved, "
          f"{len(running - reserved)} running outside this queue’s reserved IDs")
    print("ios: reservations do not prove control of a launch. Leave uncertain devices running.")
    if used >= slots:
        print("ios: no new slot. Leave other devices alone; continue independent work.")


def step(action, args, cutoff=0, mutex=None, requester=None):
    global token
    run = (os.environ.get("REVIEW_RUN_LEASE") or None) if action in ("take", "release") else None
    # Reject an ended run before touching the registry.
    if run and not owns_run(run):
        return 143
    entries = json.loads(registry.read_text()) if registry.exists() else {}
    if run and any(e.get("run") == run and e.get("descriptor") != descriptor_identity()
                   for e in entries.values()):
        return 143
    session = manual_session() if not run and action in ("take", "release") else None
    holder = gate / "holder"
    if gate.exists():
        if not holder.exists() or json.loads(holder.read_text()).get("kind") != "simulators":
            return 75 if action == "take" else 3
        previous = json.loads(holder.read_text())
        token = previous.get("token")
        if action == "take" and previous["until"] <= time.time():
            # Serialize takeover with exclusive platform checks. Never inherit a launch.
            taking = home / "ios.lock.taking"
            try:
                taking.mkdir()
            except FileExistsError:
                return 75
            try:
                if previous.get("kind") != "simulators" or json.loads(holder.read_text()) != previous:
                    return 75
                token = uuid.uuid4().hex
                save(holder, dict(kind="simulators", token=token, until=int(time.time()) + 240))
            finally:
                taking.rmdir()
        guard()
        if session and any(e.get("owner") == root and e.get("gate_token") == token
                           and not e.get("run") and e.get("session") != session for e in entries.values()):
            if action == "take":
                return 75
            # No targeted lease for this caller. device.sh still owns its waiting ticket.
            return 3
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
        # A previous gate cannot confer ownership. A running device still
        # consumes capacity and the catalogue only reuses stopped devices.
        stale = [k for k, e in entries.items() if "owner" in e and e.get("gate_token") != token]
        if stale:
            for key in stale:
                del entries[key]
            save(registry, entries)
        released = False
        failed = False
        for key, e in list(entries.items()):
            if "owner" not in e:
                continue
            mine = action == "release" and same_checkout(e) and e.get("run") == run
            # A new request never inherits power over the previous launch.
            # Only the queue watcher expires reservations.
            if not mine and action != "watch":
                continue
            if mine and run:
                if not owns_run(run):
                    raise LeaseEnded("only the gate holding the test marker may release it")
            elif e.get("run") and not e.get("starting") and (in_use(e["run"]) or harness_alive(e)):
                continue
            marker = e.get("run")
            expiry = 0 if marker else e["until"]
            if mine or max(expiry, e.get("retry", 0)) <= time.time():
                try:
                    devices = inventory(timeout=admission_limit(cutoff))
                    verify_reservation(key, e)
                    if key not in devices and any(e.get(k) for k in ("boot", "starting", "expected")):
                        # The normal list omits unavailable devices. Absence
                        # alone is not proof that the launch has stopped.
                        raise OSError(f"{key}: waiting for simulator inventory")
                    # A retired checkout cannot explicitly release this lease.
                    # Its watcher still has to verify the expired launch against
                    # the gate token, registry, device identity and live boot.
                    if not matches(key, e, devices):
                        print(f"{key}: no longer matches, left untouched", file=sys.stderr)
                        del entries[key]
                    else:
                        # The automatic gate holds the live descriptor through
                        # release. Its startup deadline must not discard a long
                        # harness result. Manual leases still expire by time.
                        until = e["until"] if mine and not run and not e.get("starting") else None
                        relinquish(key, e, devices, until, run if mine else None, cutoff)
                except (OSError, sp.SubprocessError) as error:
                    verify_reservation(key, e)
                    if cutoff and time.monotonic_ns() >= cutoff:
                        if isinstance(error, sp.TimeoutExpired):
                            return admission_timeout(key, error)
                        return 75
                    if mine and isinstance(error, sp.TimeoutExpired):
                        report_timeout(key, error)
                    failed |= mine
                    e["until"] = 0
                    e["failures"] = e.get("failures", 0) + 1
                    e["retry"] = time.time() + min(60, 2 ** min(e["failures"], 6))
                    e["error"] = str(error)
                    save(registry, entries)
                    continue
                released |= mine
                save(registry, entries)
                if action == "watch" and marker and re.fullmatch(r"ios\.run\.[A-Za-z0-9]+", marker):
                    (home / marker).unlink(missing_ok=True)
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
        slots = slot_limit()
        if owners:
            ensure_watcher()
        if any(e.get("owner") == root and e.get("run") != run for e in entries.values()):
            return 75
        if run and not owns_run(run):
            return 143
        if root not in owners:
            if len(owners) >= slots:
                return 75
            # A renewal never queues behind someone waiting for its own slot.
            # Let an older manual exclusive waiter drain the pool before a new take.
            try:
                queue = waiting(include_exclusive=True, owners=owners, cutoff=cutoff)
            except sp.TimeoutExpired as error:
                return admission_timeout(model, error)
            if queue and queue[0][1] != requester:
                return 75
        # Outside leases consume capacity but do not grant any control of a device.
        try:
            with inspecting(model, "simctl list devices"):
                raw = inventory(all_devices=True, timeout=admission_limit(cutoff))
        except sp.TimeoutExpired as error:
            if cutoff and time.monotonic_ns() >= cutoff:
                return admission_timeout(model, error)
            raise
        if cutoff and time.monotonic_ns() >= cutoff:
            return 75
        devices = {k: v for k, v in raw.items() if v[1].get("isAvailable")}
        mine = next((k for k, e in entries.items() if e.get("owner") == root), None)
        if not has_capacity(raw, entries, slots, mine):
            return 75
        try:
            if ticket and not current_request(ticket, cutoff):
                return 143
        except sp.TimeoutExpired as error:
            return admission_timeout(model, error)
        if not owners:
            ensure_watcher()
        before = {k: v.copy() for k, v in entries.items()}
        key, boot = reserve(entries, model, runtime, int(minutes), devices, run, ticket, session)
        if key is None:
            return 143

        def pending():
            return os.getppid() == requester and (not ticket or current_request(ticket))

        try:
            if boot:
                try:
                    fresh = inventory(all_devices=True, timeout=admission_limit(cutoff))
                except sp.TimeoutExpired as error:
                    return admission_timeout(key, error)
                if (not matches(key, entries[key], fresh) or not fresh[key][1].get("isAvailable")
                        or fresh[key][1]["state"] != "Shutdown"):
                    raise LeaseEnded("simulator no longer stopped")
                if not has_capacity(fresh, entries, slots, key):
                    return 75
            if not pending():
                return 143
            if cutoff and time.monotonic_ns() >= cutoff:
                return 75
            entry = entries[key]
            current = json.loads(registry.read_text()) if registry.exists() else {}
            if current != before:
                raise LeaseEnded("reservation changed during discovery")
            if boot:
                # A crash at any point during boot leaves a reclaimable launch.
                # Only this boot receives the nonce, even if the UDID is reused.
                tag = uuid.uuid4().hex
                until = entry["until"]
                entry.pop("boot", None)
                entry.update(starting=tag, until=0)
                save(registry, entries)
                publish(entries)
                fd = mutex.fileno()
                result = sp.run([sys.executable, __file__, str(home), "launch-reserved", key,
                                 str(fd), str(os.getpid()), str(until), str(ticket or "")],
                                start_new_session=True, pass_fds=(fd, 9) if run else (fd,),
                                stdin=sp.DEVNULL)
                if result.returncode:
                    return result.returncode
                latest = json.loads(registry.read_text())
                saved = latest[key]
                if not saved.get("expected") or saved != dict(entry, expected=saved["expected"]):
                    raise LeaseEnded("launch record changed")
                require_current(until, run)
                entries = latest
                entries[key] = entry
                entry.update(boot=saved["expected"], until=until)
                del entry["starting"]
            if not pending():
                return 143
            require_current(entry["until"], run)
            save(registry, entries)
        finally:
            # Publication must reflect the durable state after a failed transfer.
            entries = json.loads(registry.read_text()) if registry.exists() else before
        print(key)
        return 0
    finally:
        publish(entries)


def ios_identity(device, cutoff=0, tag=None):
    runtime, details = device
    # Some runtimes omit lastBootedAt. A reused UDID must not inherit the previous boot.
    stamp = details.get("lastBootedAt")
    if not stamp and details.get("dataPath"):
        suffix = "launchd_sim " + details["dataPath"] + "/var/run/launchd_bootstrap.plist"
        with inspecting(details.get("udid", "ios"), "ps launch identity"):
            rows = sp.check_output(["ps", "-ww", "-axo", "pid,lstart,command"], text=True,
                                   errors="replace", timeout=admission_limit(cutoff, 10)).splitlines()
        launches = [parts[:6] for row in rows if len(parts := row.split(None, 6)) == 7
                    and (parts[6] == suffix or parts[6].endswith("/" + suffix))]
        if len(launches) == 1:
            stamp = launches[0]
    if stamp and details["state"] != "Shutdown":
        if tag is None:
            tag = boot_tag(details["udid"], cutoff)
        if tag:
            return [runtime, details.get("name"), details.get("deviceTypeIdentifier"), tag, stamp]
    return None


def boot_tag(key, cutoff=0):
    with inspecting(key, "simctl getenv"):
        return sp.check_output(["xcrun", "simctl", "getenv", key, "REVIEW_BOOT_ID"],
                               text=True, timeout=admission_limit(cutoff, command_limit(10))).strip()


def verify_run(key, run):
    """Check each dispatch, including retries, without holding the scheduler during I/O."""
    def current():
        holder = json.loads((gate / "holder").read_text())
        entry = json.loads(registry.read_text())[key]
        if (not owns_run(run) or entry.get("run") != run or not same_checkout(entry)
                or holder.get("kind") != "simulators" or not holder.get("token")
                or entry.get("gate_token") != holder["token"] or entry.get("error")
                or entry.get("descriptor") != descriptor_identity() or not entry.get("boot")):
            raise LeaseEnded(f"{key}: test reservation changed")
        # owns_run and the descriptor prove the gate is still active.
        # The shared platform lease must also remain valid.
        require_current(holder["until"], run)
        return entry

    entry = current()
    device = device_inventory(key)[key]
    if (device[1]["state"] != "Booted" or ios_identity(device) != entry["boot"]
            or current() != entry):
        raise LeaseEnded(f"{key}: reserved launch changed, skipping test")

    # A child can close all inherited files and still be cleaning up.
    # Record the job-control group before handing the device to the test.
    with (home / "scheduler").open("a") as mutex:
        deadline = time.monotonic() + 3
        while True:
            try:
                fcntl.flock(mutex, fcntl.LOCK_EX | fcntl.LOCK_NB)
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    raise CapacityBusy("cannot record harness group in time")
                time.sleep(.05)
        if current() != entry:
            raise LeaseEnded(f"{key}: reservation changed before dispatch")
        entries = json.loads(registry.read_text())
        entries[key]["harness_group"] = os.getpgrp()
        save(registry, entries)


def persist_launch(key, entry, expected):
    guard()
    latest = json.loads(registry.read_text())
    if latest.get(key) != entry:
        raise LeaseEnded("launch reservation replaced")
    entry["expected"] = expected
    latest[key] = entry
    save(registry, latest)


def boot_ios(key, until, run, reservation=None, tag=None):
    tag = reservation[key]["starting"] if reservation else tag
    env = dict(os.environ, SIMCTL_CHILD_REVIEW_BOOT_ID=tag)
    if reservation:
        sim("boot", key, until=until, run=run, env=env)
    else:
        require_current(until, run)
        sp.run(["xcrun", "simctl", "boot", key], timeout=command_limit(120), check=True, env=env)
    for _ in range(10):
        require_current(until, run)
        device = device_inventory(key)[key]
        # A boot timestamp can appear before the simulator accepts commands.
        expected = ios_identity(device, tag=tag) if device[1]["state"] == "Booted" else None
        if expected:
            if reservation:
                # The watcher must verify both fields again, even if getenv now fails.
                persist_launch(key, reservation[key], expected)
            if boot_tag(key) != tag:
                raise LeaseEnded(f"{key}: simulator restarted during boot, left untouched")
            require_current(until, run)
            return expected
        time.sleep(0.25)
    raise ValueError(f"{key}: cannot verify the simulator launch")


def launch_reserved(key, descriptor, caller, until, ticket):
    """Keep the scheduler until the launch is recorded even if the caller dies."""
    global token
    fd = int(descriptor)
    if not os.path.samestat(os.fstat(fd), (home / "scheduler").stat()):
        raise LeaseEnded("invalid scheduler descriptor")
    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    entries = json.loads(registry.read_text())
    entry = entries[key]
    token = entry["gate_token"]
    guard()
    run = os.environ.get("REVIEW_RUN_LEASE") or None
    if (not entry.get("starting") or entry.get("boot") or not same_checkout(entry)
            or entry.get("run") != run
            or (run and (not owns_run(run) or entry["descriptor"] != descriptor_identity()))
            or (not run and entry.get("session") != manual_session())):
        raise LeaseEnded("launch reservation changed")
    if int(caller) <= 1 or os.getppid() != int(caller) or (ticket and not current_request(Path(ticket))):
        return 143
    try:
        boot_ios(key, float(until), run, entries)
    except (OSError, sp.SubprocessError, ValueError):
        # A driver failure does not prove that the simulator stayed off.
        if not entry.get("expected"):
            item = inventory(timeout=5).get(key)
            if item and item[1]["state"] != "Shutdown":
                persist_launch(key, entry, ios_identity(item, tag=entry["starting"]))
        raise
    return 0


def android_id(key):
    value = sp.check_output(["adb", "-s", key, "shell", "cat", "/proc/sys/kernel/random/boot_id"],
                            text=True, timeout=command_limit(10)).strip()
    return str(uuid.UUID(value))


class UntaggedBoot(OSError):
    def __init__(self, boot):
        super().__init__("emulator identity unavailable")
        self.boot = boot


class LaunchReplaced(ValueError):
    """The recorded boot ended. The current device must be left alone."""


def android_launch(key):
    # Both pending and confirmed launches need a complete, stable identity.
    # An inconclusive read must keep the original receipt for a later retry.
    try:
        return read_android_launch(key)
    except ValueError as error:
        raise OSError("emulator identity unavailable") from error


def read_android_launch(key):
    boot = android_id(key)
    tag = sp.check_output(["adb", "-s", key, "shell", "getprop", "qemu.review"],
                          text=True, timeout=command_limit(10)).strip()
    if android_id(key) != boot:
        raise ValueError("unstable emulator identity")
    if not re.fullmatch(r"[a-f0-9]{32}", tag):
        raise UntaggedBoot(boot)
    return dict(boot=boot, tag=tag)


def launch(platform, key, avd, until, run, prepare, verify):
    if platform == "ios":
        raw = device_inventory(key, all_devices=True)
        item = raw.get(key)
        if not item or not item[1].get("isAvailable") or item[1]["state"] != "Shutdown":
            raise ValueError("simulator must be stopped before this check boots it")
        entries = json.loads(registry.read_text()) if registry.exists() else {}
        if not has_capacity(raw, entries, slot_limit()):
            raise CapacityBusy(f"ios: no free slot to boot {key}")
        return boot_ios(key, until, run, tag=prepare())
    port = key.removeprefix("emulator-")
    if not (5554 <= int(port) <= 5682 and int(port) % 2 == 0 and re.fullmatch(r"[\w.-]+", avd)):
        raise ValueError("expected an AVD name and an even emulator port")
    with inspecting(key, "adb devices"):
        devices = sp.check_output(["adb", "devices"], text=True, timeout=command_limit(10)).splitlines()
    if not devices or not devices[0].startswith("List of devices attached") or any(
            row.split() and row.split()[0] == key for row in devices[1:]):
        raise ValueError("emulator port unavailable")
    nonce = prepare()
    require_current(until, run)
    process = sp.Popen(["emulator", "-avd", avd, "-port", port, "-prop", "qemu.review=" + nonce],
                       start_new_session=True,
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    try:
        sp.run(["adb", "-s", key, "wait-for-device"], timeout=command_limit(90), check=True)
        identity = android_launch(key)
        if identity["tag"] != nonce:
            raise ValueError("the device on this port is not the emulator just launched")
        if process.poll() is not None:
            raise ValueError("the new emulator exited")
        return identity
    except (OSError, ValueError, sp.SubprocessError):
        if process.poll() is None:
            verify()
            process.terminate()
        raise


def available_launch(key):
    item = device_inventory(key).get(key)
    if not item:
        # Discovery can omit an unavailable simulator. Keep its ownership
        # evidence until a later inventory confirms what happened.
        raise OSError(f"{key}: simulator unavailable, retry cleanup")
    return item


def shutdown(platform, key, proof, until=None, run=None, verify=None):
    if isinstance(proof, dict) and "pending" in proof:
        proof = pending_identity(platform, key, proof["pending"])
        if not proof:
            return
    if platform == "ios":
        item = available_launch(key)
        if not proof:
            raise ValueError("unverified simulator")
        if item[1]["state"] == "Shutdown":
            return
        # A later boot can lack our tag. A comparable timestamp can
        # disprove ownership on its own, but cannot authorize shutdown.
        if not isinstance(proof, list) or len(proof) != 5 or not proof[3] or not proof[4]:
            raise OSError("incomplete saved simulator identity")
        observed = ios_identity(item, tag=proof[3])
        if observed and not same_ios_launch(proof, observed):
            raise LaunchReplaced("simulator boot changed")
        if not same_ios_launch(proof, cleanup_identity(item)):
            raise LaunchReplaced("simulator boot changed")
        if verify:
            verify()
        require_current(until, run)
        sp.run(["xcrun", "simctl", "shutdown", key], timeout=command_limit(30), check=True)
    elif re.fullmatch(r"emulator-[0-9]+", key) and proof:
        try:
            try:
                actual = android_launch(key)
            except UntaggedBoot as error:
                # The boot ID was stable on both sides of the tag read.
                if isinstance(proof, dict) and proof.get("boot") and proof["boot"] != error.boot:
                    raise LaunchReplaced("emulator boot changed") from error
                raise
        except (OSError, sp.SubprocessError):
            # A missing emulator is already stopped. An offline device
            # still appears in the list and keeps its reservation.
            if stopped_launches(platform, [key]):
                return
            raise
        if actual != proof:
            raise LaunchReplaced("emulator boot changed")
        if verify:
            verify()
        require_current(until, run)
        sp.run(["adb", "-s", key, "emu", "kill"], timeout=command_limit(15), check=True)
    else:
        raise ValueError("emulator boot changed")


def check_releasing_copy():
    expected = os.environ.get("REVIEW_RELEASING_COPY")
    if expected:
        work = Path.cwd().stat()
        if json.loads(expected) != checkout_identity() + [work.st_dev, work.st_ino]:
            raise ValueError("the releasing checkout changed")


def current_request(ticket, cutoff=0):
    try:
        raw = ticket.read_bytes()
    except FileNotFoundError:
        return False
    data = json.loads(raw)
    if not caller_alive(data, cutoff):
        return False
    owner = data["root"]
    work = Path(owner).stat()
    here = Path.cwd().stat()
    if not os.path.samestat(work, here):
        return False
    if data.get("checkout") != checkout_identity(owner, cutoff) + [work.st_dev, work.st_ino]:
        return False
    try:
        return ticket.read_bytes() == raw
    except FileNotFoundError:
        return False


def checkout_identity(owner=root, cutoff=0):
    directory = Path(sp.check_output(["git", "rev-parse", "--absolute-git-dir"],
                                     cwd=owner, text=True, timeout=admission_limit(cutoff, 10)).strip())
    info = directory.stat()
    return [str(directory), info.st_dev, info.st_ino]


def original_checkout(owner, identity, cutoff=0):
    try:
        return bool(identity) and checkout_identity(owner, cutoff) == identity
    except (OSError, sp.CalledProcessError):
        return False


def same_checkout(entry):
    return entry.get("owner") == root and entry.get("checkout") == checkout_identity()


def verified_creation(key, name, item):
    return (isinstance(name, str) and re.fullmatch(r"Review-[0-9a-f]{32}", name)
            and str(uuid.UUID(key)) == key.lower() and item and item[1].get("name") == name)


def creator_id(run):
    return {"run": run, "descriptor": descriptor_identity()} if run else {"session": manual_session()}


def check_temporary_owner(key, run):
    for path in home.glob("ios.created.*"):
        data = json.loads(path.read_text())
        if key in data.get("creations", {}) and (
                data.get("root") != root or data.get("checkout") != checkout_identity()
                or data.get("creators", {}).get(key) != creator_id(run)):
            raise ValueError("temporary simulator belongs to another session")


def temporary(action, record, entries, args, run, verify_holder):
    checkout = checkout_identity()
    recorded = record.exists()
    data = json.loads(record.read_text()) if recorded else dict(root=root, checkout=checkout, creations={})
    if data.get("root") != root or data.get("checkout") != checkout or "creations" not in data:
        raise ValueError("unverified creation record, no simulator deleted")

    def verify():
        verify_holder(checkout)
        if record.exists() != recorded or (recorded and json.loads(record.read_text()) != data):
            raise LeaseEnded("temporary simulator ownership changed")

    owned = data["creations"]
    creator = creator_id(run)
    creators = data.setdefault("creators", {})
    if action == "create":
        model, runtime = args
        if not all(re.fullmatch(r"[a-zA-Z0-9][a-zA-Z0-9.-]*", v) for v in args):
            raise ValueError("expected device type and runtime identifiers")
        before = device_inventory(model, True)
        name = "Review-" + uuid.uuid4().hex
        verify()
        key = sp.check_output(["xcrun", "simctl", "create", name, model, runtime],
                              text=True, timeout=command_limit(45)).strip()
        item = device_inventory(key).get(key)
        if (key in before or not item or str(uuid.UUID(key)) != key.lower()
                or item[0] != runtime or item[1].get("deviceTypeIdentifier") != model
                or item[1].get("name") != name):
            raise ValueError("cannot verify the newly created simulator")
        creators[key] = creator
        owned[key] = name
        save(record, data)
        print(key)
        return
    if action == "created":
        key, = args
        if (creators.get(key) != creator or key not in owned or
                not verified_creation(key, owned[key], device_inventory(key, True).get(key))):
            raise ValueError("unknown simulator: not created by this copy")
        verify()
        print(f"── ios: {key} is recorded as created by this copy")
        return
    if not owned:
        print("── ios: this copy recorded no simulator as created: nothing is deleted")
        return
    selected = [k for k in owned if creators.get(k) == creator]
    if not selected:
        raise ValueError("no temporary simulator belongs to this session")
    for key in selected:
        name = owned[key]
        try:
            item = device_inventory(key, True).get(key)
            if (not verified_creation(key, name, item)
                    or item[1]["state"] != "Shutdown" or key in entries
                    or any(key in json.loads(p.read_text())["devices"] for p in home.glob("ios.booted.*"))):
                raise ValueError(f"{key}: cannot verify idle ownership, left untouched")
            verify()
            sp.run(["xcrun", "simctl", "delete", key], timeout=command_limit(45), check=True)
        except (ValueError, KeyError, OSError, sp.SubprocessError) as error:
            print(f"{key}: {error}", file=sys.stderr)
            continue
        del creators[key]
        del owned[key]
        save(record, data)
        print(f"── ios: deleted {key}")
    if any(key in owned for key in selected):
        raise ValueError("some simulators were retained, retry once idle")
    if not owned:
        record.unlink()


def record_path(filename):
    # /tmp is an alias on macOS. Match the directory used for enumeration
    # without following a link in place of the ownership record itself.
    path = Path(filename)
    if path.parent.resolve() != home or path.is_symlink():
        raise ValueError("invalid device record path")
    return home / path.name


def stopped_launches(platform, devices):
    if platform == "ios":
        current = device_inventory(", ".join(devices))
        return all(k in current and current[k][1]["state"] == "Shutdown" for k in devices)
    with inspecting(", ".join(devices), "adb devices"):
        rows = sp.check_output(["adb", "devices"], text=True, timeout=command_limit(10)).splitlines()
    return (rows and rows[0].startswith("List of devices attached")
            and not any(row.split() and row.split()[0] in devices for row in rows[1:]))


def manual_session():
    fields = ("CODEX_SESSION_ID", "CODEX_THREAD_ID", "CLAUDE_CODE_SESSION_ID")
    client = [os.environ.get(field) for field in fields]
    if any(client):
        return hashlib.sha256(json.dumps(client).encode()).hexdigest()
    pid = int(os.environ.get("REVIEW_DEVICE_CALLER", "0"))
    if pid > 1:
        started = sp.check_output(["ps", "-o", "lstart=", "-p", str(pid)], text=True,
                                  env=dict(os.environ, LC_ALL="C")).strip()
        if started:
            return [pid, started]
    raise ValueError("cannot identify the launching session")


def client_process(session):
    """Use a persistent client, never its temporary command shell."""
    if isinstance(session, list):
        return session
    pid = int(os.environ.get("REVIEW_DEVICE_CALLER", "0"))
    seen = set()
    while pid > 1 and pid not in seen:
        seen.add(pid)
        result = sp.run(["ps", "-o", "ppid=,lstart=,comm=", "-p", str(pid)],
                        text=True, capture_output=True, timeout=5, env=dict(os.environ, LC_ALL="C"))
        fields = result.stdout.strip().split(None, 1)
        if result.returncode or len(fields) != 2 or not fields[0].isdigit():
            break
        started, command = fields[1][:24], fields[1][24:].strip()
        if Path(command).name.lower() in ("codex", "claude"):
            return [pid, started]
        pid = int(fields[0])
    return None


def disputed_launch(platform, record, key):
    """Another launch record or reservation overrides our local proof."""
    for other in home.glob(platform + ".booted.*"):
        if other == record:
            continue
        if other.is_symlink():
            return True
        claims = json.loads(other.read_text()).get("devices")
        if not isinstance(claims, list) or key in claims:
            return True
    if record is not None and platform == "ios" and registry.exists():
        return bool(json.loads(registry.read_text()).get(key, {}).get("owner"))
    return False


def cleanup_guard(platform, record, key, verify):
    """Refresh competing claims after discovery, before acting on the proof."""
    def current():
        if verify:
            verify()
        if disputed_launch(platform, record, key):
            raise LeaseEnded("device has a separate reservation")
    return current


def watch_private_launch(platform, filename, key):
    """The launching worker sends a one-use capability over its private pipe."""
    token, lease, nonce, owner = json.load(sys.stdin)
    record = record_path(filename)
    digest = hashlib.sha256(token.encode()).hexdigest()
    mutex = home / ("scheduler" if platform == "ios" else "android.scheduler")

    def current():
        if not record.is_file() or record.is_symlink():
            return None
        data = json.loads(record.read_text())
        proof = data.get("proof", {}).get(key)
        if isinstance(proof, dict):
            tag = proof.get("pending") if "pending" in proof else proof.get("tag")
        elif isinstance(proof, list) and len(proof) == 5:
            tag = proof[3]
        else:
            return None
        if (data.get("root") == root and data.get("lease") == lease
                and data.get("checkout") == lease.get("checkout")
                and data.get("watch", {}).get(key) == digest and key in data["devices"]
                and tag == nonce):
            return data

    def active(data):
        if lease.get("run"):
            return in_use(lease["run"])
        return not runner_gone(dict(pid=owner[0], pid_started=owner[1]))

    failures = 0
    while True:
        data = current()
        if not data:
            return 3
        if active(data):
            time.sleep(2)
            continue
        with mutex.open("a") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                time.sleep(.25)
                continue
            data = current()
            if not data:
                return 3
            if active(data):
                continue

            def verify():
                # The private pipe binds this watcher to the launch even if
                # its checkout has gone. Recheck the token, lease and nonce.
                if disputed_launch(platform, record, key) or current() != data or active(data):
                    raise LeaseEnded("private device ownership changed")

            if disputed_launch(platform, record, key):
                return 3
            verify()
            try:
                shutdown(platform, key, data["proof"][key], verify=verify)
            except LaunchReplaced:
                verify()
                forget_launch(record, data, key)
                return 0
            except (OSError, sp.SubprocessError):
                failures += 1
                # Keep the proof while ownership is unchanged. Back off
                # outside the scheduler and revalidate on every attempt.
                failures = min(failures, 7)
            else:
                verify()
                forget_launch(record, data, key)
                return 0
        # Release the scheduler before retrying. Re-read all proofs.
        time.sleep(2 ** (failures - 1))


def forget_launch(record, data, key):
    data["devices"].remove(key)
    for field in ("proof", "watch"):
        data.get(field, {}).pop(key, None)
    if data["devices"]:
        save(record, data)
    else:
        record.unlink(missing_ok=True)


def stop_recorded(platform, record, data, until, run, key=None, verify=None, reserved=()):
    """A failed driver must not strand unrelated launches. A changed owner stops all work."""
    pending = []
    for device in [key] if key else list(data["devices"]):
        if verify:
            verify()
        try:
            if device in reserved:
                raise ValueError("device has a separate reservation")
            current = cleanup_guard(platform, record, device, verify)
            shutdown(platform, device, data.get("proof", {}).get(device), until, run, current)
        except LaunchReplaced as error:
            current()
            forget_launch(record, data, device)
            print(f"{device}: {error}, removed stale record, left replacement untouched", file=sys.stderr)
            continue
        except LeaseEnded:
            raise
        except (OSError, sp.SubprocessError, ValueError) as error:
            print(f"{device}: {error}, left untouched", file=sys.stderr)
            if key:
                raise
            pending.append(device)
            continue
        current()
        forget_launch(record, data, device)
        print(f"── {platform}: switched off {device}")
    if pending:
        raise ValueError("retry cleanup for " + ", ".join(pending))
    if not data["devices"]:
        record.unlink(missing_ok=True)


def manual_boot(platform, key, avd, until, run, record, data, caller, verify):
    # The worker survives a lost caller. Persist the nonce before the driver can start.
    owner = None
    current = cleanup_guard(platform, record, key, verify)

    def prepare():
        nonlocal owner
        if until is None and not run:
            owner = client_process(data["lease"]["session"])
            if not owner:
                raise LeaseEnded("no persistent client for cleanup, use a platform hold")
        current()
        if caller != os.getppid():
            raise LeaseEnded("launch cancelled")
        nonce = uuid.uuid4().hex
        data["devices"].append(key)
        data["proof"][key] = {"pending": nonce}
        # Register before launch so failed inventory and cleanup cannot
        # orphan the device. The nonce binds both pending and final proof.
        if until is None and (run or owner):
            token = secrets.token_hex(32)
            data.setdefault("watch", {})[key] = hashlib.sha256(token.encode()).hexdigest()
        save(record, data)
        if until is None and (run or owner):
            watcher = sp.Popen([sys.executable, __file__, str(home), "watch-private", platform,
                                str(record), key], start_new_session=True, stdin=sp.PIPE,
                               stdout=sp.DEVNULL, stderr=sp.DEVNULL, text=True)
            with watcher.stdin as pipe:
                json.dump([token, data["lease"], nonce, owner], pipe)
        if until is not None:
            sp.Popen([sys.executable, __file__, str(home), "exclusive", platform, str(record), "watch",
                      json.dumps(data["lease"])],
                     start_new_session=True, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        return nonce

    try:
        proof = launch(platform, key, avd, until, run, prepare, current)
        current()
        data["proof"][key] = proof
        save(record, data)
        require_current(until, run)
        if caller != os.getppid():
            raise LeaseEnded("launch interrupted")
    except (KeyError, OSError, ValueError, sp.SubprocessError):
        if key in data["devices"]:
            current()
            shutdown(platform, key, data["proof"][key], until, run, current)
            current()
            forget_launch(record, data, key)
        raise


def pending_identity(platform, key, nonce):
    if stopped_launches(platform, [key]):
        return None
    if platform == "ios":
        current = cleanup_identity(available_launch(key))
        return current if current and current[3] == nonce else None
    current = android_launch(key)
    return current if current["tag"] == nonce else None


def manual(action, platform, filename, key, avd, locking, *args, caller=None):
    record = record_path(filename)
    run = os.environ.get("REVIEW_RUN_LEASE")
    if run and not owns_run(run):
        raise ValueError("the calling test no longer holds the run lock")
    if platform == "ios" and key and not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", key):
        raise ValueError("expected one simulator UDID")
    if platform == "android" and key and not re.fullmatch(r"emulator-[0-9]+", key):
        raise ValueError("expected one emulator serial")
    mutex_path = home / ("scheduler" if platform == "ios" else "android.scheduler")
    with mutex_path.open("a") as mutex:
        fcntl.flock(mutex, fcntl.LOCK_EX)
        check_releasing_copy()
        entries = json.loads(registry.read_text()) if platform == "ios" and registry.exists() else {}
        entry = entries.get(key, {})
        if entry.get("owner"):
            if (not same_checkout(entry) or entry["until"] <= time.time() or entry.get("error")
                    or entry.get("run") != os.environ.get("REVIEW_RUN_LEASE") or action == "boot"
                    or (not run and entry.get("session") != manual_session())
                    or (run and entry.get("descriptor") != descriptor_identity())):
                raise ValueError("simulator belongs to another lease")
            global token
            holder = json.loads((gate / "holder").read_text())
            token = holder.get("token")
            if not token or entry.get("gate_token") != token:
                raise ValueError("the platform reservation changed")
            item = device_inventory(key).get(key)
            if (guard().get("kind") != "simulators" or not matches(key, entry, {key: item} if item else {})
                    or not entry.get("boot") or entry["boot"] != ios_identity(item)):
                raise ValueError("simulator launch not verified")
            verify_target(key, entry)
            require_current(entry["until"], run)
            if action == "off":
                sim("shutdown", key, until=entry["until"], run=run)
                entry.pop("boot")
                save(registry, entries)
                print(f"── ios: switched off {key}")
            return
        taking = home / (platform + ".lock.taking")
        taking.mkdir()
        directory = taking.stat()
        try:
            if locking == "platform":
                held = read_snapshot(home / (platform + ".lock/holder"))
                if (held.get("kind") != "agent" or held.get("checkout") != checkout_identity() or held.get("session") != manual_session()
                        or Path(held["root"]).resolve() != Path(root)
                        or held["until"] <= time.time()):
                    raise ValueError("a current platform hold is required")
                lease = {k: held.get(k) for k in ("pid", "pid_started", "since", "session")}
            elif locking == "off":
                # Even without a platform hold, a launch belongs to one session or run
                # in this checkout. A replacement at the same path cannot inherit it.
                lease = dict(checkout=checkout_identity(), run=run)
                if run:
                    lease["descriptor"] = descriptor_identity()
                if not run and action in ("boot", "booted", "off"):
                    lease["session"] = manual_session()
            else:
                raise ValueError("unknown device locking mode")
            until = held["until"] if locking == "platform" else None

            def verify_holder(checkout):
                if not os.path.samestat(directory, taking.stat()) or checkout != checkout_identity():
                    raise LeaseEnded("launch location changed")
                if locking == "platform":
                    latest = json.loads((home / (platform + ".lock/holder")).read_text())
                    deadline = latest.get("until")
                    if (type(deadline) not in (int, float) or not until <= deadline < float("inf")
                            or latest != dict(held, until=deadline)):
                        raise LeaseEnded("platform holder changed during device verification")
                    require_current(deadline, run)
                else:
                    require_current(None, run)

            if action in ("create", "created", "delete"):
                return temporary(action, record, entries, args, run, verify_holder)
            data = dict(root=root, checkout=checkout_identity(), lease=lease, devices=[], proof={})
            foreign = set()
            for path in home.glob(platform + ".booted.*"):
                previous = json.loads(path.read_text())
                # A dead test can leave its predecessor's launch record behind.
                # Only a new platform holder may retire stopped launches, never adopt them.
                # Older clients saved only the folder and IDs. Keep this record until
                # a verified fresh launch replaces it. It cannot authorize shutdown.
                if (action == "boot" and path == record
                        and set(previous) == {"root", "devices"} and previous["root"] == root
                        and isinstance(previous["devices"], list)
                        and stopped_launches(platform, previous["devices"])):
                    continue
                old = previous.get("lease")
                if (action == "boot" and path == record and isinstance(old, dict)
                        and "run" in old and old != lease and previous["root"] == root
                        and stopped_launches(platform, previous["devices"])):
                    continue
                if (action == "boot" and path == record and previous.get("root") == root
                        and locking == "platform" and isinstance(old, dict)
                        and set(old) - {"session"} == {"pid", "pid_started", "since"} and old != lease
                        and stopped_launches(platform, previous["devices"])):
                    continue
                if path == record:
                    if (Path(previous["root"]).resolve() != Path(root) or previous.get("lease") != lease
                            or previous.get("checkout") != data["checkout"] or "proof" not in previous):
                        raise ValueError("stale launch record")
                    data = previous
                else:
                    foreign.update(previous["devices"])
            if (key or action != "off") and foreign.intersection([key] if key else data["devices"]):
                raise ValueError(f"{platform}: {key} is not a device this copy recorded as booted (another checkout)")

            def verify():
                verify_holder(data["checkout"])
                # Only the first reservation may start without a record.
                # From prepare() onward, even failed boots must still own it.
                if action == "boot" and not data["devices"] and not record.exists():
                    return
                if json.loads(record.read_text()) != data:
                    raise LeaseEnded("launch record changed")

            if action == "boot":
                if key in data["devices"]:
                    raise ValueError("already managed, use off first")
                if platform == "ios":
                    check_temporary_owner(key, run)
                return manual_boot(platform, key, avd, until, run, record, data, caller, verify)
            if key and key not in data["devices"]:
                raise ValueError(f"{platform}: {key} is not a device this copy recorded as booted")
            if action == "booted":
                current = android_launch(key) if platform == "android" else ios_identity(device_inventory(key)[key])
                if not current or data["proof"].get(key) != current:
                    raise ValueError("device launch changed")
                verify()
                return
            stop_recorded(platform, record, data, until, run, key, verify,
                          reserved=foreign | {k for k, item in entries.items() if item.get("owner")})
        finally:
            if taking.exists() and os.path.samestat(directory, taking.stat()):
                taking.rmdir()


def runner_gone(held):
    """Match hold_ran_out: an expired clock alone cannot evict a live gate."""
    pid = held.get("pid")
    if type(pid) is not int or pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    expected = held.get("pid_started")
    if not expected:
        return False
    try:
        result = sp.run(["ps", "-o", "lstart=", "-p", str(pid)], text=True,
                        env=dict(os.environ, LC_ALL="C"), capture_output=True, timeout=5)
    except (OSError, sp.SubprocessError):
        return False
    actual = result.stdout.strip()
    return result.returncode == 0 and bool(actual) and actual != expected


def pending_holder(platform, record):
    return home / (platform + ".pending." + record.name.split(".")[-1])


def watch_exclusive(platform, filename, mode, expected):
    """Retry only driver outages. Each new attempt must match the original lease."""
    delay = 1
    pending = pending_holder(platform, record_path(filename))
    while True:
        had_pending = pending.exists()
        status = exclusive(platform, filename, mode, expected, retry_driver=True)
        # A waiting session can move the holder while we are still watching
        # its expiry. Recheck once on that transition, even without an outage.
        if status == 3 and not had_pending and pending.exists():
            continue
        if status != 75:
            return status
        # The takeover lock has been released. A new owner wins the next check.
        time.sleep(delay)
        delay = min(60, delay * 2)


def exclusive(platform, record, mode, expected=None, *, retry_driver=False):
    """Expire a legacy manual lease only while its original holder still owns the gate."""
    path = home / (platform + ".lock") / "holder"
    record = record_path(record)
    taking = home / (platform + ".lock.taking")
    pending = pending_holder(platform, record)
    displaced = False
    if mode == "watch" and expected is not None and pending.is_file() and not pending.is_symlink():
        saved = json.loads(pending.read_text())
        previous = saved.get("inherited") or {k: saved.get(k) for k in (
            "pid", "pid_started", "since", "session")}
        if previous == json.loads(expected):
            if not record.is_file() or record.is_symlink():
                return 3
            data = json.loads(record.read_text())
            if (data.get("lease") != previous or data.get("root") != saved.get("root")
                    or data.get("checkout") != saved.get("checkout")):
                return 3
            if taking.exists() or path.parent.exists():
                return 75 if retry_driver else 3
            path = pending
            displaced = True
    if not path.is_file() or path.is_symlink():
        return 3
    initial = json.loads(path.read_text())
    owner = initial["root"]
    inherited = initial.get("inherited") if initial.get("kind") == "run" else None
    if mode == "now" and initial.get("session") != manual_session():
        return 3
    if mode == "finish" and (not inherited or initial.get("pid") != os.getppid()):
        return 3
    if mode not in ("now", "finish", "watch"):
        return 3
    if initial.get("kind") != "agent" and not (inherited and mode in ("finish", "watch")):
        return 3
    if Path(owner).resolve() != Path(root):
        return 3

    lease = inherited or {k: initial.get(k) for k in ("pid", "pid_started", "since", "session")}
    if expected is not None and json.loads(expected) != lease:
        return 3

    def current():
        nonlocal initial
        if mode == "now":
            check_releasing_copy()
        if displaced and ((home / (platform + ".lock")).exists() or pending.is_symlink()):
            return False
        if not record.is_file() or not path.is_file():
            return False
        held = json.loads(path.read_text())
        if mode == "watch" and held.get("kind") == "run":
            if (held.get("inherited") != lease or held.get("session") != lease.get("session")
                    or held.get("root") != owner or held.get("checkout") != initial.get("checkout")):
                return False
            if initial["kind"] == "agent":
                initial = held
        return all(held.get(k) == initial.get(k) for k in (
            "kind", "root", "pid", "pid_started", "since", "checkout", "session", "inherited"))

    def active():
        held = json.loads(path.read_text())
        return held["until"] >= time.time() or (held.get("kind") == "run" and not runner_gone(held))

    if mode == "watch":
        while current() and active():
            time.sleep(2)
    if not current():
        return 3
    while True:
        try:
            taking.mkdir()
            break
        except FileExistsError:
            if mode != "watch" or not current():
                return 1
            try:
                if time.time() - taking.stat().st_mtime > 60:
                    return 1
            except FileNotFoundError:
                continue
            time.sleep(.2)
    directory = taking.stat()
    try:
        if not current():
            return 3
        if mode == "watch" and active():
            return 3
        data = json.loads(record.read_text())
        # Only the watcher bound to this exact lease can finish after
        # retirement. Manual requests must still come from the original copy.
        bound_watcher = mode == "watch" and expected is not None
        if (not data.get("checkout") or data["checkout"] != initial.get("checkout")
                or (not bound_watcher and not original_checkout(owner, data["checkout"]))):
            if mode == "watch":
                return 3
            raise ValueError("this launch belongs to another checkout")
        if data["root"] != owner or data.get("lease") != lease:
            return 3
        explicit = mode in ("now", "finish")
        until = json.loads(path.read_text())["until"] if explicit else None
        run = os.environ.get("REVIEW_RUN_LEASE") if explicit else None
        # Only the original watcher may clean up after expiry, under the takeover lock.
        def verify():
            if (disputed_launch(platform, record, key) or not current()
                    or not os.path.samestat(directory, taking.stat())
                    or json.loads(record.read_text()) != data):
                raise LeaseEnded("device cleanup ownership changed")
            deadline = json.loads(path.read_text())["until"]
            if explicit:
                require_current(deadline, run)
            elif deadline >= time.time():
                raise LeaseEnded("platform reservation renewed")

        # The takeover lock is considered stale after one minute. Keep
        # transient retries inside that window and recheck the holder,
        # record and launch identity on every attempt.
        retry_until = time.monotonic() + 10
        delay = .25
        while data["devices"]:
            # Visit every launch before retrying unavailable drivers.
            # Only forget launches resolved under the same reservation.
            failure = None
            disputed = False
            for key in list(data["devices"]):
                if disputed_launch(platform, record, key):
                    disputed = True
                    print(f"{key}: conflicting reservation, left untouched", file=sys.stderr)
                    continue
                verify()
                try:
                    shutdown(platform, key, data.get("proof", {}).get(key), until, run, verify)
                except LeaseEnded:
                    raise
                except (OSError, sp.SubprocessError) as error:
                    failure = error
                    continue
                except ValueError as error:
                    print(f"{key}: {error}, left untouched", file=sys.stderr)
                verify()
                data["devices"].remove(key)
                save(record, data)
            if failure:
                if mode != "watch" or time.monotonic() + delay >= retry_until:
                    if retry_driver and mode == "watch" and expected is not None:
                        return 75
                    raise failure
                time.sleep(delay)
                delay *= 2
            elif disputed:
                return 3
        record.unlink()
        if displaced:
            pending.unlink()
        return 0
    finally:
        if taking.exists() and os.path.samestat(directory, taking.stat()):
            taking.rmdir()


def iphone_target():
    """Choose a supported device type, never adopt the example device."""
    options = []
    devices = inventory(timeout=10)
    project = Path(sp.check_output(["git", "rev-parse", "--git-common-dir"],
                                   text=True, timeout=10).strip()).resolve()
    catalog = project / "review-simulators.json"
    known = json.loads(catalog.read_text()) if catalog.is_file() else {}
    if registry.is_file():
        known.update(json.loads(registry.read_text()))
    for key, (runtime, device) in devices.items():
        model = device.get("deviceTypeIdentifier", "")
        version = re.fullmatch(r"com\.apple\.CoreSimulator\.SimRuntime\.iOS-(\d+(?:-\d+)*)", runtime)
        if version and re.fullmatch(r"com\.apple\.CoreSimulator\.SimDeviceType\.iPhone-[\w.-]+", model):
            entry = known.get(key, {})
            reusable = (entry.get("project") == str(project) and "owner" not in entry
                        and not entry.get("error") and device.get("state") == "Shutdown"
                        and matches(key, entry, devices))
            options.append((reusable, tuple(map(int, version[1].split("-"))), model, runtime))
    if not options:
        raise CapacityBusy("No available iPhone type and iOS runtime")
    _, _, model, runtime = max(options)
    print(model, runtime)


def main(action, *args):
    if action == "iphone-target":
        iphone_target()
        return 0
    if action == "manual-owner":
        print(json.dumps(dict(checkout=checkout_identity(), session=manual_session())))
        return 0
    if action != "status":
        home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if home.exists() and (home.stat().st_uid != os.getuid() or home.stat().st_mode & 0o022):
        raise ValueError("device lock directory must be private")
    if action == "status":
        status(time.monotonic_ns() + 2_000_000_000)
        return 0
    if action == "start-watcher":
        sp.Popen([sys.executable, __file__, str(home), "watch"], cwd=home, start_new_session=True,
                 close_fds=True, stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        return 0
    if action == "watch-private":
        return watch_private_launch(*args)
    if action == "verify-run":
        verify_run(*args)
        return 0
    if action == "launch-reserved":
        return launch_reserved(*args)
    if action == "request-id":
        work = Path.cwd().stat()
        print(json.dumps(checkout_identity() + [work.st_dev, work.st_ino]))
        return 0
    if action == "current-request":
        return 0 if current_request(Path(args[0])) else 143
    if action == "checkout":
        print(json.dumps(checkout_identity()))
        return 0
    if action == "manual":
        if args[0] == "boot":
            fds = (9,) if os.environ.get("REVIEW_RUN_LEASE") else ()
            worker = sp.Popen([sys.executable, __file__, str(home), "manual-boot", str(os.getpid()),
                               *args[1:]], start_new_session=True, pass_fds=fds, stdin=sp.DEVNULL)
            exit_code = worker.wait()
            if not exit_code:
                print(f"── {args[1]}: {args[3]} is recorded as booted by this copy")
            return exit_code
        return manual(*args)
    if action == "manual-boot":
        return manual("boot", *args[1:], caller=int(args[0]))
    if action == "turn":
        queue = waiting(include_exclusive=True)
        return 0 if queue and queue[0][1] == int(args[0]) else 75
    if action == "exclusive":
        if len(args) == 4 and args[2] == "watch":
            return watch_exclusive(*args)
        return exclusive(*args)
    if action == "take":
        requester = os.getppid()
        if requester <= 1 or not gate_alive():
            return 143
        if len(args) in (4, 5):
            deadline = int(args[3])
            args = args[:3] + args[4:]
            # Even a busy checkout or scheduler can outlive the caller.
            if len(args) == 4 and not current_request(Path(args[3]), deadline):
                return 143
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
            if action == "release":
                check_releasing_copy()
            code = step(action, args, deadline if action == "take" else 0, mutex, requester if action == "take" else None)
            if action == "watch" and code:
                watcher.close()
        if action == "watch" and not code:
            time.sleep(3)
        else:
            return code


if __name__ == "__main__":
    try:
        sys.exit(main(*sys.argv[2:]))
    except CapacityBusy as error:
        print(error, file=sys.stderr)
        sys.exit(75)
    except (ValueError, KeyError, OSError, sp.SubprocessError) as error:
        sys.exit(f"simulator check: {error}")
