"""Trim regenerable files of idle test simulators, never installed assets or app containers."""
import fcntl
import json
from pathlib import Path
import re
import shutil
import subprocess as sp
import time


def candidates(data):
    library = data / "Library"
    for service in ("com.apple.coresymbolicationd", "com.apple.nsurlsessiond", "com.apple.sirittsd"):
        yield from (library / "Caches" / service).glob("*")
    posters = library / "Application Support/PRBPosterExtensionDataStore"
    yield from posters.glob("*/Extensions/*/configurations/*/versions/*/scratch/SnapshotCache.cachedb")
    assets = data / "private/var/MobileAsset/AssetsV2"
    for directory in assets.glob("com_apple_MobileAsset_UAF_Siri_*"):
        for suffix in ("*.download", "*.tmp"):
            yield from directory.glob(suffix)


def trim(data, cutoff):
    total = 0
    for item in candidates(data):
        if item.resolve() != item or item.stat().st_mtime >= cutoff:
            continue
        files = [item, *item.rglob("*")] if item.is_dir() else [item]
        if any(f.is_symlink() or f.stat().st_mtime >= cutoff for f in files):
            continue
        size = sum(f.stat().st_blocks * 512 for f in files)
        if item.is_dir():
            shutil.rmtree(item)
        elif item.is_file():
            item.unlink()
        else:
            continue
        total += size
    return total


def trim_idle(repo, locks):
    catalog = repo / "review-simulators.json"
    if not catalog.is_file() or not locks.is_dir():
        return
    with (locks / "scheduler").open("a") as mutex:
        fcntl.flock(mutex, fcntl.LOCK_EX)
        gate = locks / "ios.lock"
        try:
            gate.mkdir()
        except FileExistsError:
            print("iOS in use, kept caches")
            return
        try:
            known = json.loads(catalog.read_text())
            registry = locks / "simulators.json"
            entries = json.loads(registry.read_text()) if registry.exists() else {}
            if not isinstance(entries, dict):
                return
            listing = sp.check_output(["xcrun", "simctl", "list", "devices", "-j"], timeout=15)
            for runtime, devices in json.loads(listing)["devices"].items():
                for device in devices:
                    key = device["udid"]
                    entry = known.get(key)
                    if not entry or device["state"] != "Shutdown" or not device.get("isAvailable"):
                        continue
                    if not re.fullmatch(r"[a-fA-F0-9]{8}(?:-[a-fA-F0-9]{4}){3}-[a-fA-F0-9]{12}", key):
                        continue
                    lease = entries.get(key, {})
                    if not isinstance(lease, dict) or "owner" in lease or "error" in lease:
                        continue
                    if not isinstance(entry, dict):
                        continue
                    # last_copy selects a preferred worktree, not a simulator identity.
                    entry = entry.copy()
                    entry.pop("last_copy", None)
                    data = Path.home() / "Library/Developer/CoreSimulator/Devices" / key / "data"
                    expected = dict(project=str(repo), runtime=runtime, name=device["name"],
                                    model=device["deviceTypeIdentifier"])
                    if entry != expected or data.resolve() != data or str(data) != device["dataPath"]:
                        continue
                    latest = sp.check_output(["xcrun", "simctl", "list", "devices", "-j"], timeout=15)
                    if not any(d.get("udid") == key and d.get("state") == "Shutdown"
                               and d.get("isAvailable") and d.get("dataPath") == str(data)
                               and d.get("name") == expected["name"]
                               and d.get("deviceTypeIdentifier") == expected["model"]
                               for d in json.loads(latest)["devices"].get(runtime, [])):
                        continue
                    amount = trim(data, time.time() - 7 * 86400)
                    kept = sum(f.stat().st_blocks * 512 for item in candidates(data)
                               if item.resolve() == item for f in [item, *item.rglob("*")]
                               if not f.is_symlink())
                    print(f"{key}: removed {amount // 1024} KiB, kept {kept // 1024} KiB of test caches")
        finally:
            gate.rmdir()
