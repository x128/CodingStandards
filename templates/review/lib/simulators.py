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
import shutil
import stat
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


def targeted_busy(run):
    # A worker can close its inherited descriptors without leaving its group.
    if not re.fullmatch(r"ios\.run\.[A-Za-z0-9]+", run):
        return True
    return in_use(run) or not group_done(home / (run + ".group"))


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


def sim(*args, timeout=45, until=None, run=None, **options):
    if args[0] != "list":
        holder = guard()
        holder["until"] = max(holder["until"], int(time.time()) + 240)
        save(gate / "holder", holder)
    require_current(until, run)
    return sp.check_output(["xcrun", "simctl", *args], text=True, timeout=timeout, **options).strip()


def inventory(all_devices=False, timeout=45):
    return {d["udid"]: (runtime, d)
            for runtime, devices in json.loads(sim("list", "devices", "-j", timeout=timeout))["devices"].items()
            for d in devices if all_devices or d.get("isAvailable")}


@contextmanager
def saved_entry(path, exists=True):
    # save() replaces the inode. Keep the old one until registration succeeds
    # so even an exhausted disk need not accept another write to undo it.
    prior = home / (".previous-" + secrets.token_hex(16))
    if exists:
        os.link(path, prior, follow_symlinks=False)

    def restore():
        if exists:
            prior.replace(path)
        else:
            path.unlink()

    try:
        yield restore
    finally:
        prior.unlink(missing_ok=True)


def save(path, data):
    # A partial write must never match *.booted.* or *.pending.*.
    tmp = path.with_name(".saving-" + secrets.token_hex(16))
    try:
        tmp.write_text(json.dumps(data))
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def matches(key, entry, devices):
    if not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", key):
        return False
    runtime, device = devices.get(key, ("", {}))
    return (runtime == entry["runtime"] and device.get("name") == entry["name"]
            and device.get("deviceTypeIdentifier") == entry["model"])


def verify_registry(snapshot):
    guard()
    current = json.loads(registry.read_text()) if registry.exists() else {}
    if current != snapshot:
        raise LeaseEnded("reservations changed during device discovery")


def verify_reservation(key, entry):
    guard()
    if json.loads(registry.read_text()).get(key) != entry:
        raise LeaseEnded(f"{key}: reservation changed during device discovery")


def verify_launch_owner(key, entry, *, watcher=False):
    # A targeted reservation must not overrule another session's launch.
    if disputed_launch("ios", None, key):
        raise OSError(f"{key}: competing launch record, left untouched")
    # Explicit commands still need the checkout. The authenticated watcher
    # verifies an expired lease against the registry and the exact boot instead.
    if not watcher and not original_checkout(entry["owner"], entry.get("checkout")):
        raise LeaseEnded(f"{key}: cannot verify original checkout")
    verify_reservation(key, entry)


class CapacityBusy(ValueError):
    pass


def slot_limit():
    slots = int(os.environ.get("REVIEW_IOS_SLOTS", "2"))
    if slots < 1:
        raise ValueError("REVIEW_IOS_SLOTS must be positive")
    return slots


def has_capacity(inventory, entries, slots, mine=None):
    running = {key for key, (runtime, device) in inventory.items()
               if runtime.startswith("com.apple.CoreSimulator.SimRuntime.iOS-")
               and device["state"] != "Shutdown"}
    reserved = {key for key, entry in entries.items() if "owner" in entry}
    return mine in running or len(running | (reserved - {mine})) < slots


class ReplacedLaunch(ValueError):
    """The recorded launch is gone and the replacement is outside our control."""


def boot_instant(stamp):
    # Require seconds and an explicit offset. fromisoformat alone accepts
    # arbitrary separators and silently normalizes malformed offset minutes.
    if not isinstance(stamp, str) or not re.fullmatch(
            r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}"
            r"(?:\.[0-9]{1,6})?(?:Z|[+-][0-9]{2}:[0-5][0-9])", stamp):
        raise OSError("malformed simulator boot timestamp")
    try:
        return datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    except ValueError as error:
        raise OSError("invalid simulator boot timestamp") from error


def same_ios_launch(current, saved):
    """Only the spelling of an instant may vary. A boot tag remains mandatory."""
    if not current or not saved:
        return False
    if current == saved:
        return True
    if not (isinstance(current, list) and isinstance(saved, list)
            and len(current) == len(saved) == 5 and current[:4] == saved[:4] and current[3]
            and isinstance(current[4], str) and isinstance(saved[4], str)):
        return False
    return boot_instant(current[4]) == boot_instant(saved[4])



def same_cleanup_launch(expected, current):
    if not current:
        return False
    if not isinstance(expected, list) or len(expected) != 5:
        raise OSError("incomplete saved simulator identity")
    if expected[:4] == current[:4] and type(expected[4]) is not type(current[4]):
        # A boot date and the process start fields are different clocks.
        # Neither confirms nor disproves the launch recorded by the other.
        raise OSError("waiting for comparable simulator boot evidence")
    return same_ios_launch(current, expected)


def cleanup_identity(device):
    # Missing boot metadata is not evidence that the simulator restarted.
    # Preserve the claim until the driver can identify the live process.
    identity = ios_identity(device)
    if not identity and device[1]["state"] != "Shutdown":
        raise OSError("waiting for a verifiable simulator identity")
    return identity


def relinquish(key, entry, devices, until=None, run=None, *, watcher=False):
    if not matches(key, entry, devices):
        raise ValueError(f"{key}: cannot verify simulator identity")
    if devices[key][1]["state"] != "Shutdown":
        expected = entry.get("boot") or entry.get("expected")
        if not expected and entry.get("starting"):
            # Both inventory reads after boot failed. The saved nonce
            # must still match the running device before stopping it.
            expected = ios_identity(devices[key], tag=entry["starting"])
            if not expected:
                raise OSError("waiting for a verifiable boot identity")
        # A new boot can lack our tag permanently. Its timestamp alone can
        # disprove ownership, but can never authorize a shutdown.
        stamp = devices[key][1].get("lastBootedAt")
        observed = boot_instant(stamp) if stamp is not None else None
        if (observed and isinstance(expected, list) and len(expected) == 5
                and isinstance(expected[-1], str) and stamp != expected[-1]):
            saved = boot_instant(expected[-1])
            if observed > saved:
                raise ReplacedLaunch(f"{key}: simulator was restarted outside this lease")
            if observed < saved:
                raise OSError(f"{key}: simulator boot timestamp moved backwards")
        current = None
        if expected:
            try:
                current = cleanup_identity(devices[key])
            except sp.CalledProcessError:
                # A missing tag and a transient driver error share an exit
                # code. Keep the reservation on uncertainty for a later retry.
                verify_reservation(key, entry)
                latest = inventory(timeout=5).get(key)
                if latest is None:
                    raise
                observed = ios_identity(latest, tag=expected[3])
                if observed is None and latest[1]["state"] != "Shutdown":
                    raise
                if same_cleanup_launch(expected, observed):
                    if until is None:
                        # A watcher retries outside the scheduler. A manual
                        # release can confirm a transient failure immediately.
                        raise
                    current = cleanup_identity(latest)
        if not current:
            raise ValueError(f"{key}: cannot verify simulator launch")
        if not same_cleanup_launch(expected, current):
            raise ReplacedLaunch(f"{key}: simulator was restarted outside this lease")
        verify_launch_owner(key, entry, watcher=watcher)
        sim("shutdown", key, until=until, run=run)
    if entry.get("closing") and entry.get("run"):
        # The watcher can win the race after the gate closes its descriptor.
        entry["last_release"] = {k: entry[k] for k in ("owner", "checkout", "run", "closing")}
    clear_owner(entry)


def clear_owner(entry):
    entry.pop("boot", None)
    entry.pop("starting", None)
    entry.pop("expected", None)
    entry.pop("retry", None)
    entry.pop("failures", None)
    entry.pop("error", None)
    entry.pop("run", None)
    entry.pop("harness_group", None)
    entry.pop("descriptor", None)
    entry.pop("closing", None)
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
                    not entry.get("boot") or not same_ios_launch(ios_identity(devices[key]), entry["boot"])):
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
        devices = inventory()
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


def caller_alive(request):
    if request.get("session") is None:
        return True
    caller = request.get("caller")
    if not isinstance(caller, list) or len(caller) != 2:
        return False
    pid, stamp = caller
    if not isinstance(pid, int) or pid <= 1 or not stamp:
        return False
    result = sp.run(["ps", "-o", "lstart=", "-p", str(pid)], text=True,
                    env=dict(os.environ, LC_ALL="C"), capture_output=True, timeout=5)
    return result.returncode == 0 and result.stdout.strip() == stamp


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
            if started and started == request["pid_started"] and caller_alive(request):
                kind = ("targeted" if request.get("simulator") else
                        "run" if path.name.startswith("ios.run-waiting.") else "manual")
                queue.append((path.stat().st_mtime_ns, pid, request["root"], kind))
        except (OSError, KeyError, TypeError, ValueError):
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


def step(action, args, cutoff=0, mutex=None, requester=None):
    global token
    finishing = action == "finish-run"
    if finishing:
        action = "release"
    run = (os.environ.get("REVIEW_RUN_LEASE") or None) if action in ("take", "release") else None
    if finishing and (not run or not re.fullmatch(r"ios\.run\.[A-Za-z0-9]+", run)):
        return 143
    if run and not finishing and not owns_run(run):
        return 143
    entries = json.loads(registry.read_text()) if registry.exists() else {}
    if run:
        for entry in entries.values():
            if entry.get("run") != run:
                continue
            if action == "release" and not same_checkout(entry):
                return 143
            if finishing:
                if entry.get("closing") != os.getppid():
                    return 143
            elif entry.get("descriptor") != descriptor_identity():
                return 143
    if finishing and not any(e.get("run") == run for e in entries.values()):
        for entry in entries.values():
            receipt = entry.get("last_release", {})
            if (receipt.get("run") == run and receipt.get("closing") == os.getppid()
                    and same_checkout(receipt)):
                return 0
        return 3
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
                if finishing:
                    if targeted_busy(run) or harness_alive(e):
                        return 75
                else:
                    if not owns_run(run):
                        raise LeaseEnded("only the gate holding the test marker may release it")
                    # An inherited lock cannot distinguish our handle from a worker's.
                    # Let the authenticated gate close its copy before checking the last user.
                    e["closing"] = os.getppid()
                    save(registry, entries)
                    return 76
            elif e.get("run") and (targeted_busy(e["run"]) or harness_alive(e)):
                continue
            marker = e.get("run")
            expiry = 0 if marker else e["until"]
            if mine or max(expiry, e.get("retry", 0)) <= time.time():
                try:
                    devices = inventory()
                    verify_launch_owner(key, e, watcher=action == "watch")
                    marker = e.get("run")
                    if marker and (targeted_busy(marker) or harness_alive(e)):
                        if mine:
                            return 75
                        continue
                    # Only a manual lease expires by time alone. An automatic run
                    # has already proved ownership and finished its last worker.
                    if key not in devices and any(e.get(k) for k in ("boot", "starting", "expected")):
                        # The normal list omits unavailable devices. Absence
                        # alone is not proof that the launch has stopped.
                        raise OSError(f"{key}: waiting for simulator inventory")
                    until = e["until"] if mine and not run and not e.get("starting") else None
                    relinquish(key, e, devices, until, watcher=action == "watch")
                except ValueError as error:
                    verify_reservation(key, e)
                    # Missing evidence must never authorize shutdown. The holder can
                    # retry until expiry. Keep the last unresolved launch for diagnosis
                    # without allowing an expired reservation to occupy a slot forever.
                    print(f"{error}, left untouched", file=sys.stderr)
                    failed |= mine
                    if mine and not isinstance(error, ReplacedLaunch):
                        e["error"] = str(error)
                    else:
                        e["unresolved"] = dict(owner=e["owner"], checkout=e.get("checkout"),
                                               boot=e.get("boot") or e.get("expected"), error=str(error))
                        clear_owner(e)
                except (OSError, sp.SubprocessError) as error:
                    verify_reservation(key, e)
                    failed |= mine
                    if mine:
                        print(f"{key}: release incomplete: {error}. Please retry with device.sh release ios",
                              file=sys.stderr)
                    # Explicit retries keep the original deadline, including
                    # manual reservations without a run descriptor.
                    if not mine:
                        e["until"] = 0
                    e["failures"] = e.get("failures", 0) + 1
                    e["retry"] = time.time() + min(60, 2 ** min(e["failures"], 6))
                    e["error"] = str(error)
                    save(registry, entries)
                    continue
                else:
                    released |= mine
                save(registry, entries)
                if marker:
                    for suffix in (".group", ".group.tmp", ""):
                        try:
                            (home / (marker + suffix)).unlink(missing_ok=True)
                        except OSError as error:
                            print(f"ios: cleanup {error}", file=sys.stderr)
        if action == "release":
            return 1 if failed else (0 if released else 3)
        if action == "watch":
            return 0 if any("owner" in e for e in entries.values()) else 3
        model, runtime, minutes = args[:3]
        ticket = Path(args[3]) if len(args) == 4 else None
        validate_target(model, runtime, minutes)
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
            queue = waiting(include_exclusive=True, owners=owners)
            if queue and queue[0][1] != requester:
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
        mine = next((k for k, e in entries.items() if e.get("owner") == root), None)
        if not has_capacity(raw, entries, slots, mine):
            return 75
        if ticket and not current_request(ticket):
            return 143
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
                fresh = inventory(all_devices=True)
                if (not matches(key, entries[key], fresh) or not fresh[key][1].get("isAvailable")
                        or fresh[key][1]["state"] != "Shutdown"):
                    raise LeaseEnded("simulator no longer stopped")
                if not has_capacity(fresh, entries, slots, key):
                    return 75
            if not pending():
                return 143
            # Discovery may have outlived the reservation we read under the gate.
            verify_registry(before)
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
            save(registry, entries)
        finally:
            # Publication must reflect the durable state after a failed transfer.
            entries = json.loads(registry.read_text()) if registry.exists() else before
        print(key)
        return 0
    finally:
        publish(entries)


def ios_identity(device, tag=None, *, require_tag=False):
    runtime, details = device
    # Some runtimes omit lastBootedAt. A reused UDID must not inherit the previous boot.
    stamp = details.get("lastBootedAt")
    if not stamp and details.get("dataPath"):
        suffix = "launchd_sim " + details["dataPath"] + "/var/run/launchd_bootstrap.plist"
        rows = sp.check_output(["ps", "-ww", "-axo", "pid,lstart,command"], text=True,
                               errors="replace", timeout=10).splitlines()
        launches = [parts[:6] for row in rows if len(parts := row.split(None, 6)) == 7
                    and (parts[6] == suffix or parts[6].endswith("/" + suffix))]
        if len(launches) == 1:
            stamp = launches[0]
    if (stamp or require_tag) and details["state"] != "Shutdown":
        if tag is None:
            # A failed command cannot tell us whether this boot was replaced.
            # Keep the launch proof for the same retry path as a timeout.
            tag = boot_tag(details["udid"])
        if require_tag and not tag:
            raise OSError(f"{details['udid']}: cannot read simulator boot tag")
        if tag:
            return [runtime, details.get("name"), details.get("deviceTypeIdentifier"), tag, stamp]
    return None


def boot_tag(key):
    return sp.check_output(["xcrun", "simctl", "getenv", key, "REVIEW_BOOT_ID"],
                           text=True, timeout=10).strip()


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
    device = inventory()[key]
    if (device[1]["state"] != "Booted" or not same_ios_launch(ios_identity(device), entry["boot"])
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
        sp.run(["xcrun", "simctl", "boot", key], timeout=45, check=True, env=env)
    for _ in range(10):
        require_current(until, run)
        device = inventory()[key]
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
                persist_launch(key, entry, ios_identity(item, entry["starting"]))
        raise
    return 0


def android_id(key):
    value = sp.check_output(["adb", "-s", key, "shell", "cat", "/proc/sys/kernel/random/boot_id"],
                            text=True, timeout=10).strip()
    return str(uuid.UUID(value))


class UntaggedBoot(OSError):
    def __init__(self, boot):
        super().__init__("emulator identity unavailable")
        self.boot = boot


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
                          text=True, timeout=10).strip()
    if android_id(key) != boot:
        raise ValueError("unstable emulator identity")
    if not re.fullmatch(r"[a-f0-9]{32}", tag):
        raise UntaggedBoot(boot)
    return dict(boot=boot, tag=tag)


def launch(platform, key, avd, until, run, prepare, started=None):
    if platform == "ios":
        raw = inventory(all_devices=True)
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
    devices = sp.check_output(["adb", "devices"], text=True, timeout=10).splitlines()
    if not devices or not devices[0].startswith("List of devices attached") or any(
            row.split() and row.split()[0] == key for row in devices[1:]):
        raise ValueError("emulator port unavailable")
    nonce = prepare()
    require_current(until, run)
    process = sp.Popen(["emulator", "-avd", avd, "-port", port, "-prop", "qemu.review=" + nonce],
                       start_new_session=True,
                       stdin=sp.DEVNULL, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
    verify = None
    try:
        if started:
            verify = started(process.pid)
        now = require_current(until, run)
        wait = 90 if until is None else min(90, until - now)
        sp.run(["adb", "-s", key, "wait-for-device"], timeout=wait, check=True)
        require_current(until, run)
        identity = android_launch(key)
        if identity["tag"] != nonce:
            raise ValueError("the device on this port is not the emulator just launched")
        if process.poll() is not None:
            raise ValueError("the new emulator exited")
        require_current(until, run)
        # start_new_session makes the launcher the group leader. Its children
        # can outlive it, so a dead launcher alone does not free the port.
        if type(process.pid) is int:
            identity["pgid"] = process.pid
        return identity
    except (OSError, ValueError, sp.SubprocessError):
        # A transferred or expired reservation belongs to recovery. Never
        # terminate a launcher on the strength of the old reservation alone.
        if process.poll() is None and (not started or verify):
            if verify:
                verify()
            require_current(until, run)
            process.terminate()
        raise


def android_matches(key, proof):
    if isinstance(proof, dict):
        proof = {k: v for k, v in proof.items() if k != "pgid"}
    try:
        return android_launch(key) == proof
    except UntaggedBoot as error:
        if isinstance(proof, dict) and proof.get("boot") and proof["boot"] != error.boot:
            return False
        raise


def android_stopped(key, proof):
    group = proof.get("pgid") if isinstance(proof, dict) else None
    if (type(group) is not int or not 1 < group < 2**31
            or not (proof.get("pending") or (proof.get("boot") and proof.get("tag")))):
        return False
    try:
        os.killpg(group, 0)
    except ProcessLookupError:
        rows = sp.check_output(["adb", "devices"], text=True, timeout=10).splitlines()
        return bool(rows and rows[0].startswith("List of devices attached") and not any(
            row.split() and row.split()[0] == key for row in rows[1:]))
    except OSError:
        return False
    return False


def available_launch(key):
    item = inventory().get(key)
    if not item:
        # Discovery can omit an unavailable simulator. Keep its ownership
        # evidence until a later inventory confirms what happened.
        raise OSError(f"{key}: simulator unavailable, retry cleanup")
    return item


def shutdown(platform, key, proof, until=None, run=None, verify=None):
    if isinstance(proof, dict) and "pending" in proof:
        if platform == "android" and android_stopped(key, proof):
            return False
        proof = pending_identity(platform, key, proof["pending"])
        if not proof:
            return False
    if platform == "ios":
        item = available_launch(key)
        if not proof:
            raise ValueError("unverified simulator")
        if item[1]["state"] == "Shutdown":
            return False
        # A later boot can lack our tag. A comparable timestamp can
        # disprove ownership on its own, but cannot authorize shutdown.
        if not isinstance(proof, list) or len(proof) != 5 or not proof[3] or not proof[4]:
            raise OSError("incomplete saved simulator identity")
        observed = ios_identity(item, tag=proof[3])
        if observed and not same_cleanup_launch(proof, observed):
            raise ReplacedLaunch("simulator boot changed")
        if not same_cleanup_launch(proof, cleanup_identity(item)):
            raise ReplacedLaunch("simulator boot changed")
        if verify:
            verify()
        require_current(until, run)
        sp.run(["xcrun", "simctl", "shutdown", key], timeout=30, check=True)
    elif re.fullmatch(r"emulator-[0-9]+", key) and proof:
        if android_stopped(key, proof):
            return False
        if not android_matches(key, proof):
            raise ReplacedLaunch("emulator boot changed")
        if verify:
            verify()
        require_current(until, run)
        sp.run(["adb", "-s", key, "emu", "kill"], timeout=15, check=True)
    else:
        raise ValueError("emulator boot changed")
    return True


def check_releasing_copy():
    expected = os.environ.get("REVIEW_RELEASING_COPY")
    if expected:
        work = Path.cwd().stat()
        if json.loads(expected) != checkout_identity() + [work.st_dev, work.st_ino]:
            raise ValueError("the releasing checkout changed")


def current_request(ticket):
    try:
        raw = ticket.read_bytes()
    except FileNotFoundError:
        return False
    data = json.loads(raw)
    if not caller_alive(data):
        return False
    owner = data["root"]
    work = Path(owner).stat()
    here = Path.cwd().stat()
    if not os.path.samestat(work, here):
        return False
    if data.get("checkout") != checkout_identity(owner) + [work.st_dev, work.st_ino]:
        return False
    try:
        return ticket.read_bytes() == raw
    except FileNotFoundError:
        return False


def checkout_identity(owner=root):
    directory = Path(sp.check_output(["git", "rev-parse", "--absolute-git-dir"],
                                     cwd=owner, text=True, timeout=10).strip())
    info = directory.stat()
    return [str(directory), info.st_dev, info.st_ino]


def original_checkout(owner, identity):
    try:
        return bool(identity) and checkout_identity(owner) == identity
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
        before = inventory(True)
        name = "Review-" + uuid.uuid4().hex
        verify()
        key = sp.check_output(["xcrun", "simctl", "create", name, model, runtime],
                              text=True, timeout=45).strip()
        item = inventory().get(key)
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
        if creators.get(key) != creator or key not in owned or not verified_creation(key, owned[key], inventory(True).get(key)):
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
            item = inventory(True).get(key)
            if (not verified_creation(key, name, item)
                    or item[1]["state"] != "Shutdown" or key in entries
                    or any(key in json.loads(p.read_text())["devices"] for p in home.glob("ios.booted.*"))):
                raise ValueError(f"{key}: cannot verify idle ownership, left untouched")
            verify()
            sp.run(["xcrun", "simctl", "delete", key], timeout=45, check=True)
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


def stopped_launches(platform, devices, proofs=None):
    if platform == "ios":
        current = inventory()
        return all(k in current and current[k][1]["state"] == "Shutdown" for k in devices)
    return all(android_stopped(key, (proofs or {}).get(key)) for key in devices)


def outstanding_devices(held):
    launches = held.get("launches") or {}
    # An explicit empty marker is written after the last confirmed stop.
    if held.get("shutdowns") == {}:
        return set()
    return {k for k, v in launches.items() if not v or held.get("shutdowns", {}).get(k) != v}


def old_android_port(previous, key, checkout):
    """Recognize only the single-port format used before launcher group tracking."""
    if (previous.get("root") != root or previous.get("checkout") != checkout
            or previous.get("devices") != [key] or not isinstance(previous.get("proof"), dict)
            or set(previous["proof"]) != {key}):
        return False
    proof = previous["proof"][key]
    if (not isinstance(proof, dict) or set(proof) != {"boot", "tag"}
            or not isinstance(proof["tag"], str) or not re.fullmatch(r"[a-f0-9]{32}", proof["tag"])):
        return False
    try:
        return str(uuid.UUID(str(proof["boot"]))) == proof["boot"]
    except ValueError:
        return False


def lease_only(held):
    return not {"launches", "shutdown_until", "shutdowns", "deferred_watch"}.intersection(held)


def retire_replaced_receipt(record, data, held):
    """Finish an interrupted upgrade without discarding a later receipt."""
    prior = data.get("replaced_receipt")
    if (isinstance(prior, dict) and record.name.startswith("android.booted.")
            and lease_only(prior) and prior.get("kind") == "run"
            and prior.get("inherited") and prior["inherited"] != data.get("lease")
            and all(prior.get(k) == held.get(k) for k in ("root", "checkout", "session"))):
        pending = record.with_name(record.name.replace(".booted.", ".pending.", 1))
        if pending.is_file() and not pending.is_symlink() and json.loads(pending.read_text()) == prior:
            pending.unlink()


def can_retire(platform, previous, held):
    if held is not None:
        launches = held.get("launches")
        proofs = previous.get("proof", {})
        if (held.get("inherited") != previous.get("lease") or not launches
                or not outstanding_devices(held).issubset(previous["devices"])
                or any(not proofs.get(k) or proofs[k] != launches.get(k)
                       for k in previous["devices"])):
            return False
    return stopped_launches(platform, previous["devices"], previous.get("proof"))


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


def stop_recorded(platform, record, data, until, run, key=None, *, reserved=(), keep_empty=False, manual_receipts=False, completed=None, verify=None, confirm=None):
    """Retry unreachable devices later without stranding other verified launches."""
    pending = []
    disputed = []
    if completed is None:
        completed = {}
    for device in [key] if key else list(data["devices"]):
        proof = data.get("proof", {}).get(device)
        try:
            if verify:
                verify()
            if device in reserved or disputed_launch(platform, record, device):
                disputed.append(device)
                continue
            # Retry a failed record write without sending another shutdown.
            if device in completed:
                if completed[device] != proof:
                    raise LeaseEnded("launch changed after shutdown")
            else:
                guard = cleanup_guard(platform, record, device, verify)
                stopped = shutdown(platform, device, proof, until, run, guard)
                completed[device] = proof
                action = "switched off" if stopped else "already stopped"
                print(f"── {platform}: {action} {device}")
        except ReplacedLaunch as error:
            # Only the original launch is retired. Never stop its successor.
            print(f"{device}: {error}, returning obsolete reservation", file=sys.stderr)
        except LeaseEnded:
            raise
        except (OSError, sp.SubprocessError, ValueError) as error:
            print(f"{device}: {error}, left untouched", file=sys.stderr)
            pending.append(device)
            continue
        cleanup_guard(platform, record, device, verify)()
        if confirm:
            confirm()
        if manual_receipts:
            data.setdefault("manual_stops", {})[device] = proof
        if keep_empty:
            # Commit the reason for removing the row with the removal itself.
            data.setdefault("released", {})[device] = proof
        data["devices"].remove(device)
        data.get("proof", {}).pop(device, None)
        data.get("watch", {}).pop(device, None)
        save(record, data)
    if pending:
        reason = "retry cleanup for " + ", ".join(pending)
        if disputed:
            reason += ". Conflicting reservation: " + ", ".join(disputed)
        raise ValueError(reason)
    if disputed:
        # A competing claim needs a new ownership check, not a driver retry.
        raise LeaseEnded("conflicting reservation: " + ", ".join(disputed))
    if not (keep_empty or manual_receipts) and not data["devices"]:
        record.unlink(missing_ok=True)


@contextmanager
def takeover(taking, mode):
    """Keep long manual and background operations visible to retire()."""
    identity = taking.lstat()
    guard = os.open(taking, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if not (os.path.samestat(identity, os.fstat(guard))
                and os.path.samestat(identity, taking.lstat())):
            raise LeaseEnded("takeover lock changed")
        try:
            yield identity, guard
        finally:
            # Remove only our directory, while retire still sees the lock.
            wait = 0.25
            while True:
                try:
                    if os.path.samestat(identity, taking.lstat()):
                        taking.rmdir()
                    break
                except FileNotFoundError:
                    break
                except OSError:
                    if mode != "watch" and wait > 0.25:
                        raise
                    time.sleep(wait)
                    wait = min(wait * 2, 60)
    finally:
        os.close(guard)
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
            except ReplacedLaunch:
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




def pending_identity(platform, key, nonce):
    if stopped_launches(platform, [key]):
        return None
    if platform == "ios":
        current = cleanup_identity(available_launch(key))
        if not current:
            raise ValueError("unverified simulator launch")
        tag = current[3]
    else:
        current = android_launch(key)
        tag = current["tag"]
    if tag != nonce:
        raise ReplacedLaunch("pending launch was replaced")
    return current


def targeted_command(action, key, entries, run):
    entry = entries[key]
    if (not same_checkout(entry) or entry["until"] <= time.time() or entry.get("error")
            or entry.get("run") != run or action == "boot"
            or (not run and entry.get("session") != manual_session())
            or (run and entry.get("descriptor") != descriptor_identity())):
        raise ValueError("simulator belongs to another lease")
    global token
    holder = json.loads((gate / "holder").read_text())
    token = holder.get("token")
    if not token or entry.get("gate_token") != token:
        raise ValueError("the platform reservation changed")
    item = inventory().get(key)
    if guard().get("kind") != "simulators" or not item or not matches(key, entry, {key: item}):
        raise ValueError("simulator launch not verified")
    stopped = action == "off" and item[1].get("state") == "Shutdown"
    if not stopped and (not entry.get("boot") or not same_ios_launch(ios_identity(item), entry["boot"])):
        raise ValueError("simulator launch not verified")
    verify_launch_owner(key, entry)
    require_current(entry["until"], run)
    if action == "off":
        if not stopped:
            sim("shutdown", key, until=entry["until"], run=run)
        if "boot" in entry:
            entry.pop("boot")
            save(registry, entries)
        print(f"── ios: {'already off' if stopped else 'switched off'} {key}")


def manual(action, platform, filename, key, avd, locking, *args, caller=None):
    record = record_path(filename)
    marker = os.environ.get("REVIEW_RUN_LEASE")
    run = marker or None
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
        # release already attempted the reservation under its own lock.
        # Only the independent manual record remains in this pass.
        all_ios = (action == "off" and platform == "ios" and not key
                   and not os.environ.get("REVIEW_RELEASING_COPY"))
        if all_ios and entries:
            owned = [udid for udid, item in entries.items()
                     if item.get("owner") == root and item.get("run") == run
                     and (run or item.get("session") == manual_session())]
            candidates = [udid for udid in owned if entries[udid].get("boot")]
            # A repeated off has no boot proof left. Keep it on the targeted lease.
            if not candidates and locking == "platform" and not record.is_file():
                candidates = owned
            if len(candidates) > 1:
                raise ValueError("specify one leased simulator UDID")
            if candidates:
                key = candidates[0]
            elif not record.is_file() and any(item.get("owner") and item.get("boot")
                                              for item in entries.values()):
                raise ValueError("no recorded simulator belongs to this session")
        targeted_error = None
        if entries.get(key, {}).get("owner"):
            combined = all_ios and locking == "off" and record.is_file()
            try:
                targeted_command(action, key, entries, run)
            except LeaseEnded:
                raise
            except (OSError, sp.SubprocessError, ValueError) as error:
                if not combined:
                    raise
                targeted_error = error
            if not combined:
                return
            # A separately recorded launch still has its own proof.
            key = ""
        taking = home / (platform + ".lock.taking")
        taking.mkdir()
        with takeover(taking, "manual") as (directory, _):
            if locking == "platform":
                held = json.loads((home / (platform + ".lock/holder")).read_text())
                if (held.get("kind") != "agent" or held.get("checkout") != checkout_identity() or held.get("session") != manual_session()
                        or Path(held["root"]).resolve() != Path(root)
                        or held["until"] <= time.time()):
                    raise ValueError("a current platform hold is required")
                lease = {k: held.get(k) for k in ("pid", "pid_started", "since", "session")}
            elif locking == "off":
                # Even without a platform hold, a launch belongs to one session or run
                # in this checkout. A replacement at the same path cannot inherit it.
                # Preserve the exact marker in standalone receipts written by earlier clients.
                lease = dict(checkout=checkout_identity(), run=marker)
                if run:
                    lease["descriptor"] = descriptor_identity()
                if not run and action in ("boot", "booted", "off"):
                    lease["session"] = manual_session()
            else:
                raise ValueError("unknown device locking mode")
            until = held["until"] if locking == "platform" else None

            def verify_holder(checkout, *, registering=False):
                if not os.path.samestat(directory, taking.stat()) or checkout != checkout_identity():
                    raise LeaseEnded("launch location changed")
                if locking == "platform":
                    latest = json.loads((home / (platform + ".lock/holder")).read_text())
                    deadline = latest.get("until")
                    if (type(deadline) not in (int, float) or not until <= deadline < float("inf")
                            or latest != dict(held, until=deadline)):
                        raise LeaseEnded("platform holder changed during device verification")
                # shutdown checks the lease immediately before the driver call.
                # A confirmed stop can outlast it and still needs its receipt.
                if action != "off" and not registering:
                    require_current(deadline if locking == "platform" else None, run)

            if action in ("create", "created", "delete"):
                return temporary(action, record, entries, args, run, verify_holder)
            data = dict(root=root, checkout=checkout_identity(), lease=lease, devices=[], proof={})
            foreign = set()
            # Read both inventories under the same lock. A lost or truncated
            # device list cannot free launches still owed by a previous owner.
            receipts = {}
            if action == "boot":
                for pending in home.glob(platform + ".pending.*"):
                    path = pending.with_name(pending.name.replace(".pending.", ".booted.", 1))
                    receipts[path] = (pending, json.loads(pending.read_text()))
            for path in home.glob(platform + ".booted.*"):
                previous = json.loads(path.read_text())
                pending, prior = receipts.pop(path, (None, None))
                # A dead test can leave its predecessor's launch record behind.
                # Only a new platform holder may retire stopped launches, never adopt them.
                # Older clients saved only the folder and IDs. Keep this record until
                # a verified fresh launch replaces it. It cannot authorize shutdown.
                if (action == "boot" and path == record
                        and set(previous) == {"root", "devices"} and previous["root"] == root
                        and isinstance(previous["devices"], list)
                        and can_retire(platform, previous, prior)):
                    continue
                old = previous.get("lease")
                if (action == "boot" and path == record and isinstance(old, dict)
                        and "run" in old and old != lease and previous["root"] == root
                        and can_retire(platform, previous, prior)):
                    continue
                # No process group was saved by older clients. An absent
                # serial alone cannot retire their record. Retain it until
                # launch verifies a fresh nonce on that exact port and saves
                # the new boot. Never adopt or stop the previous launch.
                if (action == "boot" and platform == "android" and locking == "platform"
                        and path == record and isinstance(old, dict)
                        and set(old) - {"session"} == {"pid", "pid_started", "since"} and old != lease
                        and old_android_port(previous, key, data["checkout"])):
                    if prior is not None:
                        if (not lease_only(prior) or prior.get("kind") != "run"
                                or prior.get("inherited") != old or not runner_gone(prior)
                                or any(prior.get(k) != held[k] for k in ("root", "checkout", "session"))):
                            raise ValueError("unresolved earlier device transfer")
                        data["replaced_receipt"] = prior
                    continue
                if (action == "boot" and path == record and previous.get("root") == root
                        and locking == "platform" and isinstance(old, dict)
                        and set(old) - {"session"} == {"pid", "pid_started", "since"} and old != lease
                        and can_retire(platform, previous, prior)):
                    path.unlink()
                    # A verified stopped boot no longer needs a recovery receipt.
                    if pending:
                        pending.unlink(missing_ok=True)
                    continue
                if path == record:
                    if (Path(previous["root"]).resolve() != Path(root) or previous.get("lease") != lease
                            or previous.get("checkout") != data["checkout"] or "proof" not in previous):
                        raise ValueError("stale launch record")
                    data = previous
                else:
                    foreign.update(previous["devices"])
                    if prior:
                        foreign.update(outstanding_devices(prior))
            for path, (_, prior) in receipts.items():
                reserved = outstanding_devices(prior)
                if path == record and reserved:
                    raise ValueError("unresolved launch record for this checkout")
                foreign.update(reserved)
            tracked = locking == "platform" and "watched" in held
            if tracked and not matches_watch(held, data):
                raise ValueError("device list changed since boot")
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
                def snapshot():
                    try:
                        return record.read_bytes()
                    except FileNotFoundError:
                        return None

                before = snapshot()
                with saved_entry(record, before is not None) as restore:
                    data.pop("manual_stops", None)
                    expected = before
                    pending = None
                    def prepare():
                        nonlocal pending
                        if caller and caller != os.getppid():
                            raise LeaseEnded("launch cancelled")
                        verify_boot()
                        nonce = uuid.uuid4().hex
                        if locking == "off":
                            owner = None if run else client_process(lease["session"])
                            if not run and not owner:
                                raise LeaseEnded("no persistent client for cleanup, use a platform hold")
                            token = secrets.token_hex(32)
                            data.setdefault("watch", {})[key] = hashlib.sha256(token.encode()).hexdigest()
                        draft = dict(data, devices=[*data["devices"], key],
                                     proof={**data["proof"], key: {"pending": nonce}})
                        save(record, draft)
                        pending = json.dumps(draft).encode()
                        if locking == "off":
                            watcher = sp.Popen([sys.executable, __file__, str(home), "watch-private",
                                                platform, str(record), key], start_new_session=True,
                                               stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.DEVNULL, text=True)
                            with watcher.stdin as pipe:
                                json.dump([token, lease, nonce, owner], pipe)
                        return nonce

                    spawned = False
                    def started(group):
                        nonlocal pending, expected, spawned
                        spawned = True
                        if type(group) is int:
                            expected = pending
                            # Recording a child for recovery is safe after expiry
                            # only while the same holder still owns this record.
                            verify_boot(registering=True)
                            draft = json.loads(pending)
                            draft["proof"][key]["pgid"] = group
                            save(record, draft)
                            pending = json.dumps(draft).encode()
                        expected = pending
                        return verify_boot

                    def verify_boot(*, registering=False):
                        if disputed_launch(platform, record, key):
                            raise LeaseEnded("device has a separate reservation")
                        check_releasing_copy()
                        verify_holder(data["checkout"], registering=registering)
                        if snapshot() != expected:
                            raise LeaseEnded("ownership changed before the launch could be recorded")

                    def rollback(proof):
                        try:
                            verify_boot()
                            shutdown(platform, key, proof, until, run, verify_boot)
                        except ReplacedLaunch:
                            pass
                        except (KeyError, OSError, ValueError, sp.SubprocessError):
                            # An expired lease cannot stop a device. Leave recovery to
                            # the watcher bound to this exact holder and launch proof.
                            if locking == "platform" and expected != before:
                                verify_boot(registering=True)
                                start_watch(platform, record, held, lease, json.loads(expected)["proof"])
                            raise
                        if expected != before:
                            verify_boot()
                            restore()

                    try:
                        proof = launch(platform, key, avd, until, run, prepare, started)
                    except (KeyError, OSError, ValueError, sp.SubprocessError):
                        if pending:
                            expected = pending
                            if platform == "android" and not spawned:
                                verify_boot()
                                restore()
                            else:
                                rollback(json.loads(pending)["proof"][key])
                        raise
                    data["proof"][key] = proof
                    data["devices"].append(key)
                    expected = pending or before
                    published = False
                    try:
                        verify_boot()
                        if caller and caller != os.getppid():
                            raise LeaseEnded("launch interrupted")
                        save(record, data)
                        published = True
                        expected = json.dumps(data).encode()
                        verify_boot()
                        if platform == "android" and not android_matches(key, proof):
                            raise ReplacedLaunch("the emulator changed during recording")
                        verify_boot()
                        if locking == "platform":
                            start_watch(platform, record, held, lease, data["proof"])
                    except (OSError, ValueError, sp.SubprocessError):
                        expected = json.dumps(data).encode() if published else pending or before
                        rollback(proof)
                        raise
                if locking == "platform":
                    retire_replaced_receipt(record, data, held)
                require_current(until, run)
                return
            if key and key not in data["devices"]:
                raise ValueError(f"{platform}: {key} is not a device this copy recorded as booted")
            if action == "booted":
                proof = data["proof"].get(key)
                same_launch = (android_matches(key, proof) if platform == "android"
                           else same_ios_launch(ios_identity(inventory()[key]), proof))
                if not proof or not same_launch:
                    raise ValueError("device launch changed")
                verify()
                return
            if locking == "platform":
                retire_replaced_receipt(record, data, held)
            try:
                stop_recorded(platform, record, data, until, run, key, manual_receipts=tracked, verify=verify,
                              reserved=foreign | {k for k, item in entries.items() if item.get("owner")})
            finally:
                if tracked:
                    update_watch(home / (platform + ".lock/holder"), held, record, data)
            if targeted_error:
                raise targeted_error


def matches_watch(held, data):
    # A release can commit its inventory and then lose the holder write.
    # Only a matching receipt accounts for a missing launch on retry.
    expected = held["watched"]
    live = data["proof"]
    stopped = data.get("manual_stops", {})
    return (isinstance(stopped, dict) and sorted(data["devices"]) == sorted(live)
            and all(proof and expected.get(k) == proof for k, proof in live.items())
            and all(k in live or stopped.get(k) == proof for k, proof in expected.items()))


def update_watch(path, held, record, data):
    # Keep even the final receipt until the holder reflects the confirmed stops.
    if not record.is_file() or json.loads(record.read_text()) != data:
        return
    if json.loads(path.read_text()) != held:
        return
    if held["watched"] != data["proof"]:
        save(path, dict(held, watched=data["proof"]))
    if not data["devices"]:
        record.unlink()


def start_watch(platform, record, held, lease, proofs):
    expected = watch_id(held, lease, proofs)
    # The inventory is readable by other sessions. Pass a fresh credential
    # only to the child, never in the command line or launch record.
    token = secrets.token_hex(32)
    path = home / (platform + ".lock/holder")
    if json.loads(path.read_text()) != held:
        raise LeaseEnded("holder changed before watcher registration")
    registered = dict(held, watched=proofs, watch_key=hashlib.sha256(token.encode()).hexdigest())
    with saved_entry(path) as restore:
        child = sp.Popen([sys.executable, __file__, str(home), "exclusive", platform,
                          str(record), "watch", expected], start_new_session=True,
                         close_fds=True, stdin=sp.PIPE, stdout=sp.DEVNULL, stderr=sp.DEVNULL)
        try:
            save(path, registered)
            child.stdin.write(token.encode())
            child.stdin.close()
        except OSError:
            if json.loads(path.read_text()) == registered:
                restore()
            raise
        finally:
            if not child.stdin.closed:
                child.stdin.close()


def watch_id(held, lease, proofs):
    # A previous launch may be switched off before the watcher wakes. Bind
    # every remaining device separately, so removal never grants new rights.
    identity = [held["root"], held["checkout"], held["session"], lease]
    def digest(value):
        return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
    return ":".join([digest(identity), *(digest([identity, k, v]) for k, v in proofs.items())])


def retire(platform):
    """Retire an abandoned takeover without interrupting an active shutdown."""
    if platform not in ("android", "ios"):
        raise ValueError("unknown platform")
    taking = home / (platform + ".lock.taking")
    try:
        fd = os.open(taking, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            before = os.fstat(fd)
            if time.time() - before.st_mtime > 60 and os.path.samestat(before, taking.lstat()):
                taking.rmdir()
        finally:
            os.close(fd)
    except (FileNotFoundError, BlockingIOError):
        return


def register_worker():
    """Only a live attempt can register its caller, while it still holds fd 9."""
    name = os.environ.get("E2E_ATTEMPT", "")
    if not re.fullmatch(r"ios\.run\.[A-Za-z0-9]+\.group", name):
        return 75
    record = home / name
    pid = os.getppid()
    if pid <= 1 or not os.path.samestat(os.fstat(9), record.lstat()):
        return 75
    # Require both a live lock and the open description which already owns it.
    with record.open() as probe:
        try:
            fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            pass
        else:
            return 75
    fcntl.flock(9, fcntl.LOCK_EX | fcntl.LOCK_NB)
    if not json.loads(record.read_text()).get("attempt"):
        return 75
    identity = descriptor_identity()
    if not identity or not any(
            entry.get("run") == name[:-len(".group")] and entry.get("descriptor") == identity
            and same_checkout(entry) for entry in json.loads(registry.read_text()).values()):
        return 75
    born = sp.check_output(["ps", "-o", "lstart=", "-p", str(pid)], text=True,
                           env=dict(os.environ, LC_ALL="C"), timeout=5).strip()
    if not born or pid != os.getppid():
        return 75
    save(record.with_name(f"{name}.worker.{pid}"), dict(pid=pid, pid_started=born))
    return 0


def group_members(group):
    # procps ps -g selects a session. pgrep -g selects the process group.
    result = sp.run(["pgrep", "-g", str(group)], text=True, capture_output=True, timeout=1)
    pids = result.stdout.split()
    if result.returncode or result.stderr or not pids or not all(
            re.fullmatch(r"[1-9][0-9]*", pid) for pid in pids):
        return None
    return sorted(pids)


def group_done(record):
    """The harness leader can exit before the last test in its process group."""
    try:
        data = json.loads(record.read_text())
    except FileNotFoundError:
        return True
    except (OSError, ValueError):
        return False
    if isinstance(data, dict) and data.get("attempt"):
        try:
            with record.open("r") as marker:
                fcntl.flock(marker, fcntl.LOCK_EX | fcntl.LOCK_NB)
                for worker in record.parent.glob(record.name + ".worker.*"):
                    if worker.suffix == ".new":
                        continue
                    if not runner_gone(json.loads(worker.read_text())):
                        return False
                    worker.unlink(missing_ok=True)
        except (OSError, ValueError):
            return False
    group = data.get("group") if isinstance(data, dict) else None
    if type(group) is not int or not 1 < group <= 2147483647:
        return False
    try:
        os.kill(-group, 0)
    except ProcessLookupError:
        return True
    except OSError:
        return False
    try:
        # A terminated process awaiting reaping cannot use a device.
        members = None
        selector = ["-g", str(group)]
        if sys.platform != "darwin":
            members = group_members(group)
            if not members:
                return False
            selector = ["-p", ",".join(members)]
        status = sp.run(["ps", *selector, "-o", "pgid=,pid=,stat=,lstart="],
                        env=dict(os.environ, LC_ALL="C"), text=True, capture_output=True, timeout=1)
    except (OSError, sp.SubprocessError):
        return False
    rows = [line.split(None, 3) for line in status.stdout.splitlines() if line.strip()]
    if status.returncode or status.stderr or any(len(row) != 4 for row in rows):
        return False
    states = []
    for pgid, pid, state, started in rows:
        if pgid != str(group):
            continue
        expected = data.get("group_started")
        if pid == pgid and isinstance(expected, str) and expected and started.strip() != expected:
            return True
        states.append(state)
    if not states or not all(state.startswith("Z") for state in states):
        return False
    if members is None:
        return True
    # A worker may have joined or disappeared between the two observations.
    try:
        return len(states) == len(members) and group_members(group) == members
    except (OSError, sp.SubprocessError):
        return False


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


def restore(platform, filename, pending, expected):
    """Reclaim an idle platform solely to finish this checkout's abandoned release."""
    record, pending = record_path(filename), record_path(pending)
    lock = home / (platform + ".lock")
    taking = home / (platform + ".lock.taking")
    taking.mkdir()
    with takeover(taking, "recover"):
        check_releasing_copy()
        held = json.loads(pending.read_text())
        if (held != expected or held.get("root") != root or held.get("checkout") != checkout_identity()
                or held.get("session") != manual_session() or not held.get("inherited")):
            return 3
        data = json.loads(record.read_text()) if record.exists() else {}
        terminal = held.get("shutdowns") == {} and not record.exists()
        if not terminal and not data.get("lease"):
            return 3
        if not terminal and data["lease"] != held["inherited"]:
            # Another lease proves neither shutdown nor transfer. Leave the
            # original receipt intact until its own launch is accounted for.
            return 3
        if not runner_gone(held):
            return 3
        if lock.exists():
            return 75
        if lease_only(held):
            # Old transfers carried only a lease. Never use a mutable inventory
            # to authorize shutdown. The original owner may instead acknowledge
            # launches independently confirmed stopped, under the takeover lock.
            keys, proofs = data.get("devices"), data.get("proof")
            if (held.get("kind") != "run" or data.get("root") != root
                    or data.get("checkout") != held["checkout"]
                    or not isinstance(keys, list) or not keys or not all(isinstance(k, str) for k in keys)
                    or not isinstance(proofs, dict) or set(proofs) != set(keys)
                    or not all(proofs.values()) or not stopped_launches(platform, keys, proofs)
                    or json.loads(pending.read_text()) != held or json.loads(record.read_text()) != data):
                return 3
            pending.unlink()
            record.unlink()
            return 0
        if held.get("shutdown_until", 0) <= time.time() and not held.get("deferred_watch"):
            return 3
    # Leave the receipt in place through a failed driver call. The expiry
    # watcher and manual retries use the same proofs and slot acquisition.
    return release_record(platform, record, "recover", held, lock, pending)


def exclusive(platform, record, mode, expected=None):
    """Expire a legacy manual lease only while its original holder still owns the gate."""
    record = record_path(record)
    lock = home / (platform + ".lock")
    result = release_record(platform, record, mode, expected, lock, lock / "holder")
    if mode != "watch" or result != 3 or not record.name.startswith(platform + ".booted."):
        return result
    # A waiter preserved the old proofs before removing the expired holder.
    # Only the original watcher can authenticate this receipt after expiry.
    receipt = record.with_name(record.name.replace(".booted.", ".pending.", 1))
    if receipt.is_symlink() or not receipt.is_file():
        return 3
    return release_record(platform, record, mode, expected, lock, receipt)


def release_record(platform, record, mode, expected, lock, path):
    displaced = path.parent == home
    taking = home / (platform + ".lock.taking")

    def observe(read):
        # Wait only outside the takeover lock. Never reuse stale holder data.
        pause = 0.25
        while True:
            try:
                return read()
            except FileNotFoundError:
                return None
            except (OSError, json.JSONDecodeError):
                if mode != "watch":
                    raise
                time.sleep(pause)
                pause = min(60, pause * 2)

    initial = observe(lambda: json.loads(path.read_text()))
    if not initial or initial.get("kind") not in ("run", "agent") or not initial.get("root"):
        return 3
    owner = initial["root"]
    inherited = initial.get("inherited") if initial.get("kind") == "run" else None
    if displaced and not inherited and mode != "watch":
        return 3
    if mode in ("now", "finish", "recover") and initial.get("session") != manual_session():
        return 3
    if mode == "recover" and (not inherited or initial != expected
                              or type(initial.get("shutdown_until")) not in (int, float)):
        return 3
    if mode == "finish" and (not inherited or initial.get("pid") != os.getppid()):
        return 3
    if mode not in ("now", "finish", "recover", "watch"):
        return 3
    if initial.get("kind") != "agent" and not (inherited and mode in ("finish", "recover", "watch")):
        return 3
    if Path(owner).resolve() != Path(root):
        return 3

    if inherited and (not isinstance(inherited, dict) or not inherited.get("session")
                      or inherited["session"] != initial.get("session")):
        return 3
    lease = inherited or {k: initial[k] for k in ("pid", "pid_started", "since", "session")}

    def shutdown_deadline(held):
        return min(held["until"], held.get("shutdown_until", held["until"]))

    # A deferred expiry job can run once under the original watcher's
    # restrictions. It grants no new lease, boot, or manual off operation.
    deferred = mode == "recover" and initial.get("deferred_watch")
    if mode == "recover" and "deferred_watch" in initial and (
            not isinstance(deferred, str) or not deferred
            or not isinstance(initial.get("shutdown_until"), (int, float))
            or shutdown_deadline(initial) > time.time()):
        return 3
    if mode == "watch":
        if not isinstance(expected, tuple):
            return 3
        expected, token = expected
        if initial.get("watch_key") != hashlib.sha256(token).hexdigest():
            return 3
    if mode == "watch" or deferred:
        owner_id, *permitted = (deferred or expected or "").split(":")
        if owner_id != watch_id(initial, lease, {}):
            return 3

    # Only the authenticated watcher or its saved expiry receipt may
    # outlive the checkout. All live requests still require that copy.
    def owns_checkout(held):
        return mode == "watch" or deferred or original_checkout(owner, held.get("checkout"))

    completed = {}
    original_launches = None
    runner = initial if inherited else None
    def current():
        nonlocal runner
        if mode in ("now", "recover"):
            check_releasing_copy()
        held = json.loads(path.read_text())
        try:
            if not stat.S_ISREG(record.lstat().st_mode):
                return None
        except FileNotFoundError:
            # A watcher follows the authenticated transfer until expiry even
            # while its inventory is missing. stop() still requires the file
            # before any driver call.
            waiting = (mode == "watch" and held.get("kind") == "agent"
                       and held.get("watched") and held["until"] > time.time())
            if not waiting and not (held.get("inherited") and (held.get("shutdowns") == {}
                    or (mode == "watch" and held.get("launches")))):
                return None
        if any(held.get(k) != initial.get(k) for k in ("root", "checkout", "session")):
            return None
        if mode == "watch":
            if runner is None and held.get("kind") == "run" and held.get("inherited") == lease:
                runner = held
            if runner is not None:
                fields = ("kind", "pid", "pid_started", "since", "inherited", "launches", "shutdown_until")
                return held if all(held.get(k) == runner.get(k) for k in fields) else None
        if all(held.get(k) == initial.get(k)
               for k in ("kind", "pid", "pid_started", "since", "inherited", "launches", "shutdown_until")):
            return held
        return None

    def finish(held):
        if current() != held:
            return 3
        if displaced:
            path.unlink()
            return 0
        if mode in ("recover", "watch") and held.get("inherited"):
            # The runner has exited. Retire only this exact hold under .taking.
            retired = home / ("returned-" + secrets.token_hex(16))
            path.parent.rename(retired)
            shutil.rmtree(retired)
            return 0
        del held["inherited"]
        del held["shutdowns"]
        held.pop("launches", None)
        held.pop("shutdown_until", None)
        held.pop("deferred_watch", None)
        save(path, held)
        return 0

    def still_active(held):
        return (shutdown_deadline(held) >= time.time() or
                (held.get("kind") == "run" and
                 (not runner_gone(held) or not group_done(lock / "group"))))

    def defer(held):
        # Called under the takeover lock. Never use an incomplete or
        # returning inventory to decide which launches the watcher owns.
        # Either deadline can trigger the watcher. Keep the same boundary
        # on retry, even if the inventory returns after both deadlines.
        if (mode == "watch" and held.get("inherited")
                and isinstance(held.get("shutdown_until"), (int, float))
                and time.time() >= shutdown_deadline(held)
                and held.get("launches") and current() == held):
            job = watch_id(held, lease, held["launches"])
            if set(job.split(":")[1:]).issubset(permitted):
                save(path, dict(held, deferred_watch=job))
        return 3

    def stop(refresh):
        nonlocal original_launches
        refresh()
        held = current()
        if not held:
            return 3
        if mode == "recover":
            if held != initial:
                return 3
            if not runner_gone(held):
                return 75
        if mode == "watch" and still_active(held):
            return None
        if mode != "watch" and held.get("kind") == "run" and not group_done(lock / "group"):
            return 75
        pending = held.get("inherited") and held.get("shutdowns") == {}
        try:
            data = json.loads(record.read_text())
        except FileNotFoundError:
            if pending:
                return finish(held) if owns_checkout(held) else 3
            if mode == "watch" and held.get("inherited") and held.get("launches"):
                # The inventory vanished between observation and acquisition.
                # Drop the slot before considering another attempt.
                return None
            return 3
        except (json.JSONDecodeError, UnicodeDecodeError):
            if mode == "watch" and held.get("inherited"):
                return defer(held)
            raise
        # The holder is the only source of authority. Incomplete evidence
        # cannot establish either a successful stop or a new launch.
        if (not isinstance(data, dict) or not isinstance(data.get("devices"), list)
                or not all(isinstance(key, str) for key in data["devices"])
                or not isinstance(data.get("proof", {}), dict)):
            return defer(held)
        if pending and data.get("devices") != []:
            return defer(held)
        if (data.get("checkout") != initial.get("checkout")
                or not data.get("checkout") or not owns_checkout(held)):
            if mode == "watch":
                return defer(held)
            raise ValueError("this launch belongs to another checkout")
        if data.get("root") != owner or data.get("lease") != lease:
            return defer(held)
        # A retry may see fewer devices after partial success. It must never
        # pick up a replacement launch, even under the same lease.
        launches = {key: data.get("proof", {}).get(key) for key in data["devices"]}
        tracked = held.get("kind") == "agent" and "watched" in held
        if tracked and ("proof" not in data or not matches_watch(held, data)):
            return 3
        if mode == "watch" or deferred:
            if deferred and held.get("deferred_watch") != deferred:
                return defer(held)
            observed = watch_id(initial, lease, launches).split(":")[1:]
            if not set(observed).issubset(permitted):
                return defer(held)
        if held.get("inherited") and not pending:
            # A new finish process has no memory of an earlier failed driver
            # call. Compare with the boot proofs saved at the actual handoff.
            transferred = held.get("launches")
            if not isinstance(transferred, dict) or any(
                    not proof or transferred.get(key) != proof for key, proof in launches.items()):
                return defer(held)
            # Every inherited device must still be present or have a matching
            # receipt. An empty or truncated record alone proves nothing.
            receipts = data.get("released", {})
            if (not transferred or not isinstance(receipts, dict)
                    or any(held.get("shutdowns", {}).get(k) != v for k, v in receipts.items())
                    or set(receipts).intersection(launches)
                    or {**launches, **receipts} != transferred):
                return defer(held)
        retire_replaced_receipt(record, data, held)
        if original_launches is None:
            original_launches = launches
        elif any(k not in original_launches or original_launches[k] != proof
                 for k, proof in launches.items()):
            return 3
        explicit = mode in ("now", "finish", "recover") and not deferred
        until = shutdown_deadline(held) if explicit else None
        if mode == "recover" and not deferred:
            # A departed runner cannot shorten or renew the original owner's authority.
            until = held["shutdown_until"]
        run = os.environ.get("REVIEW_RUN_LEASE") if explicit else None
        if explicit:
            require_current(until, run)
        transferred = bool(held.get("inherited"))
        if transferred:
            completed.update(held.get("shutdowns", {}))
        def verify():
            refresh()
            # Inventory may outlive the checkout, the launch record or the hold.
            if (not owns_checkout(held) or current() != held
                    or json.loads(record.read_text()) != data):
                raise LeaseEnded("ownership changed during device verification")

        def confirm():
            nonlocal held
            # A fresh process must be able to check each completion even if
            # writing the device list fails or another driver stays offline.
            updated = dict(held, shutdowns=completed.copy())
            if updated != held:
                save(path, updated)
                held = updated

        try:
            stop_recorded(platform, record, data, until, run, keep_empty=transferred,
                          manual_receipts=tracked, completed=completed, verify=verify, confirm=confirm if transferred else None)
        except (OSError, sp.SubprocessError, json.JSONDecodeError):
            # A stopped emulator cannot identify itself after a failed
            # checkout check or record write. Keep proof only with its holder.
            if transferred and completed and current() == held:
                save(path, dict(held, shutdowns=completed))
            raise
        finally:
            if tracked:
                update_watch(path, held, record, data)
        if transferred:
            # Empty shutdowns means only the empty record and holder remain.
            if current() != held or json.loads(record.read_text()) != data:
                return 3
            if not pending:
                held = dict(held, shutdowns={})
                save(path, held)
            if current() != held or json.loads(record.read_text()) != data:
                return 3
            record.unlink(missing_ok=True)
            return finish(held)
        if displaced and not record.exists():
            # stop_recorded removed the inventory while we held the slot.
            # Only retire this exact receipt. A successor owns its own holder.
            receipt = dict(held, watched={}) if tracked else held
            if path.is_symlink() or json.loads(path.read_text()) != receipt:
                return 3
            path.unlink()
        return 0

    def under_lock(missing):
        try:
            taking.mkdir()
        except FileExistsError:
            # There may never be another queue client after a crashed release.
            retire(platform)
            taking.mkdir()
        with takeover(taking, mode) as (identity, guard):
            def refresh():
                # Earlier waiters only check the directory age. Leave it empty
                # so they can also retire a dead watcher.
                if not (os.path.samestat(identity, os.fstat(guard))
                        and os.path.samestat(identity, taking.lstat())):
                    raise LeaseEnded("takeover lock changed")
                os.utime(guard, None)

            # Saving an expiry job needs the takeover guard, never a device slot.
            # Contention and failed writes use the same retry as shutdown.
            if missing:
                if current() != held or record.exists():
                    return None
                return defer(held)

            if displaced:
                # A normal acquisition also uses mkdir. Never borrow a successor's
                # slot, and always drop our temporary claim before backing off.
                try:
                    lock.mkdir()
                except FileExistsError:
                    if mode == "watch":
                        raise
                    return 75
                try:
                    return stop(refresh)
                finally:
                    lock.rmdir()

            # Keep only brief retries inside the queue's three-second takeover
            # grace. A slow driver keeps exclusive access while it is active.
            # Longer backoff happens outside the lock and rechecks ownership.
            remaining = 3
            pause = 0.25
            while True:
                try:
                    return stop(refresh)
                except LeaseEnded:
                    raise
                except (OSError, ValueError, sp.SubprocessError):
                    if mode != "watch" or pause >= remaining:
                        raise
                    time.sleep(pause)
                    remaining -= pause
                    pause *= 2
                    if not os.path.samestat(identity, taking.lstat()):
                        return 3

    delay = 0.25
    missing_until = None
    while True:
        held = observe(current)
        if not held:
            return 3
        watching = mode == "watch"
        # Expiry ends manual authority, but the original watcher still owes
        # cleanup. Never claim a slot to wait for a missing inventory.
        missing = (watching and held.get("inherited") and held.get("shutdowns") != {}
                   and held.get("launches") and not record.exists())
        if missing:
            if not owns_checkout(held):
                return 3
            # Allow one maximum retry interval after expiry for a late file.
            # No manual extension. Leave the receipt intact on permanent loss.
            if missing_until is None:
                window = max(0, held.get("shutdown_until", 0) - time.time())
                missing_until = time.monotonic() + window + 60
            left = missing_until - time.monotonic()
            if left > 0:
                time.sleep(min(delay, left, 5))
                delay = min(delay * 2, 5)
                continue
        elif watching and still_active(held):
            time.sleep(2)
            continue
        try:
            result = under_lock(missing)
            if result is None:
                continue
            return result
        except LeaseEnded:
            if watching:
                return 3
            raise
        except (OSError, ValueError, sp.SubprocessError):
            if not watching:
                raise
        # A shutdown timeout can exceed the takeover grace period. Recheck
        # ownership before every retry, even if a new holder won in the meantime.
        time.sleep(delay)
        delay = min(delay * 2, 5 if displaced else 60)


def validate_target(model, runtime, minutes):
    if not (re.fullmatch(r"com\.apple\.CoreSimulator\.SimDeviceType\.[\w.-]+", model)
            and re.fullmatch(r"com\.apple\.CoreSimulator\.SimRuntime\.iOS-\d+[\w.-]*", runtime)
            and 1 <= int(minutes) <= 1440):
        raise ValueError("expected an iOS model identifier, runtime identifier and 1–1440 minutes")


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
    if action == "validate-target":
        validate_target(*args)
        return 0
    if action == "register-worker":
        return register_worker()


    if action == "iphone-target":
        iphone_target()
        return 0
    if action == "manual-owner":
        print(json.dumps(dict(checkout=checkout_identity(), session=manual_session())))
        return 0
    home.mkdir(mode=0o700, parents=True, exist_ok=True)
    if home.stat().st_uid != os.getuid() or home.stat().st_mode & 0o022:
        raise ValueError("device lock directory must be private")
    if action == "group-done":
        return 0 if group_done(Path(args[0])) else 75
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
            status = worker.wait()
            if not status:
                print(f"── {args[1]}: {args[3]} is recorded as booted by this copy")
            return status
        return manual(*args)
    if action == "manual-boot":
        return manual("boot", *args[1:], caller=int(args[0]))
    if action == "turn":
        queue = waiting(include_exclusive=True)
        return 0 if queue and queue[0][1] == int(args[0]) else 75
    if action == "retire":
        retire(*args)
        return 0
    if action == "restore":
        return restore(*args[:3], json.loads(args[3]))
    if action == "exclusive":
        if len(args) >= 3 and args[2] == "watch":
            if len(args) != 4 or sys.stdin.isatty():
                return 3
            token = sys.stdin.buffer.read(64)
            if not re.fullmatch(b"[0-9a-f]{64}", token):
                return 3
            return exclusive(*args[:3], (args[3], token))
        if len(args) == 4 and args[2] == "recover":
            return exclusive(*args[:3], json.loads(args[3]))
        return exclusive(*args)
    if action == "take":
        requester = os.getppid()
        if requester <= 1 or not gate_alive():
            return 143
        if len(args) in (4, 5):
            deadline = int(args[3])
            args = args[:3] + args[4:]
            # Even a busy checkout or scheduler can outlive the caller.
            if len(args) == 4 and not current_request(Path(args[3])):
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
            if action in ("release", "finish-run"):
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
