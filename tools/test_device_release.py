"""Device ownership tests using only synthetic records and command doubles."""
import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path = Path(__file__).resolve().parents[1] / "templates/review/lib/simulators.py"
        spec = importlib.util.spec_from_file_location("simulators", path)
        self.s = s = importlib.util.module_from_spec(spec)
        with patch.object(sys, "argv", ["test", tmp.name]):
            with patch.object(sys, "path", [str(path.parent), *sys.path]):
                spec.loader.exec_module(s)
        # Importing the CLI as a module must never use the caller's checkout for locks.
        s.home = Path(tmp.name).resolve()
        s.gate = s.home / "ios.lock"
        s.registry = s.home / 'simulators.json'
        s.sp = Mock(TimeoutExpired=subprocess.TimeoutExpired)
        s.sp.SubprocessError = subprocess.SubprocessError
        s.sp.CalledProcessError = subprocess.CalledProcessError
        s.sp.DEVNULL = subprocess.DEVNULL
        s.sp.run = Mock()
        s.sp.Popen = Mock()
        s.sp.check_output = Mock(return_value="List of devices attached\n")
        s.checkout_identity = Mock(return_value=["dir", 1, 2])
        s.manual_session = Mock(return_value="mine")
        s.time = Mock()
        s.time.time.return_value = 10
        environment = patch.dict(s.os.environ, {}, clear=True)
        environment.start()
        self.addCleanup(environment.stop)

    def test_expiry_during_boot(self):
        s = self.s
        child = s.sp.Popen.return_value
        child.poll.return_value = None
        def identify(key):
            s.time.time.return_value = 21
            return {"tag": s.sp.Popen.call_args.args[0][-1].split("=")[1]}
        s.android_launch = identify
        with self.assertRaises(s.LeaseEnded):
            s.launch("android", "emulator-5554", "Test", 20, None, lambda: "a" * 32)
        # Only the registered watcher can recover an expired launch.
        child.terminate.assert_not_called()
        self.assertEqual(len(s.sp.run.call_args_list), 1)
        self.assertEqual(s.sp.run.call_args.kwargs["timeout"], 10)

    def android_owner(self):
        s = self.s
        gate = s.home / "android.lock"
        gate.mkdir()
        s.save(gate / "holder", dict(root=s.root, checkout=s.checkout_identity(), kind="agent",
                                    pid=123, pid_started="then", since=1, session="mine", until=20))
        s.start_watch = Mock()
        s.sp.Popen.return_value.poll.return_value = None
        return gate / "holder"

    def test_expiry_during_final_record_does_not_report_success(self):
        s = self.s
        self.android_owner()
        record = s.home / "android.booted.test"
        key = "emulator-5554"
        s.android_launch = lambda _: {"tag": s.sp.Popen.call_args.args[0][-1].split("=")[1]}
        original = s.save
        def delayed(path, data):
            original(path, data)
            if path == record and "pending" not in data["proof"][key]:
                s.time.time.return_value = 21
        s.save = delayed
        with self.assertRaisesRegex(s.LeaseEnded, "lease ended"):
            s.manual("boot", "android", str(record), key, "Test", "platform")
        s.start_watch.assert_called_once()
        s.sp.Popen.return_value.terminate.assert_not_called()
        self.assertIn("emulator-5554", json.loads(record.read_text())["proof"])
        self.assertNotIn("emu", s.sp.run.call_args.args[0])

    def test_holder_changes_during_last_android_identity_read(self):
        s = self.s
        holder = self.android_owner()
        record = s.home / "android.booted.test"
        def identify(key):
            if record.exists() and "pending" not in record.read_text():
                s.save(holder, dict(json.loads(holder.read_text()), session="other"))
            return {"tag": s.sp.Popen.call_args.args[0][-1].split("=")[1]}
        s.android_launch = identify
        with self.assertRaisesRegex(s.LeaseEnded, "holder changed"):
            s.manual("boot", "android", str(record), "emulator-5554", "Test", "platform")
        s.sp.Popen.return_value.terminate.assert_not_called()
        s.start_watch.assert_not_called()
        self.assertIn("emulator-5554", json.loads(record.read_text())["proof"])
        self.assertNotIn("emu", s.sp.run.call_args.args[0])

    def test_foreign_only_reservation_is_not_a_successful_shutdown(self):
        s = self.s
        s.save(s.registry, {"other": dict(owner="/other", boot="identity", session="other")})
        with self.assertRaises(ValueError):
            s.manual("off", "ios", str(s.home / "ios.booted.test"), "", "", "off")
        s.sp.run.assert_not_called()

    def mixed(self, mode):
        s = self.s
        a, b = "emulator-5554", "emulator-5556"
        record = s.home / "android.booted.test"
        gate = s.home / "android.lock"
        gate.mkdir()
        lease = dict(pid=123, pid_started="then", since=1, session="mine")
        owner = dict(root=s.root, checkout=s.checkout_identity())
        s.save(gate / "holder", dict(**owner, **lease, kind="agent", until=20))
        s.save(record, dict(**owner, lease=lease, devices=[a,b], proof={a:"a",b:"b"}))
        s.sp.check_output.return_value = f"List of devices attached\n{a} offline\n{b} device\n"
        s.android_launch = Mock(side_effect=[subprocess.CalledProcessError(1, "adb"), "b"])
        def release():
            if mode == "manual":
                return s.manual("off", "android", str(record), "", "", "platform")
            return s.exclusive("android", str(record), mode)
        with self.assertRaises((ValueError, subprocess.SubprocessError)):
            release()
        self.assertEqual(json.loads(record.read_text())["devices"], [a])
        self.assertEqual(s.sp.run.call_args.args[0], ["adb","-s",b,"emu","kill"])
        s.android_launch = Mock(return_value="a")
        release()
        self.assertFalse(record.exists())
        self.assertEqual(s.sp.run.call_args.args[0], ["adb","-s",a,"emu","kill"])

    def test_manual_release_matches_instant_and_boot_tag(self):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        record = str(s.home / "ios.booted.test")
        proof = ["ios", "A", "M", "tag", "2025-03-01T10:00:00Z"]
        entry = dict(owner=s.root, checkout=s.checkout_identity(), run=None, session="mine",
                     gate_token="same", until=20, boot=proof, runtime="ios", name="A", model="M")
        s.save(s.registry, {key: entry})
        s.gate.mkdir()
        s.save(s.gate / "holder", dict(token="same", kind="simulators", until=900))
        device = dict(udid=key, state="Booted", name="A", deviceTypeIdentifier="M",
                      lastBootedAt="2025-03-01T12:00:00.000+02:00")
        s.inventory = Mock(return_value={key: ("ios", device)})
        s.sim = Mock()
        s.boot_tag = Mock(return_value="tag")
        def request(action):
            s.manual(action, "ios", record, key, "", "platform")
        with patch.object(s, "boot_tag", return_value="other"), self.assertRaises(ValueError):
            request("off")
        with patch.dict(device, lastBootedAt="2025-03-01T12:00:01+02:00"), self.assertRaises(ValueError):
            request("off")
        s.sim.assert_not_called()
        self.assertEqual(json.loads(s.registry.read_text())[key], entry)
        request("booted")
        request("off")
        s.sim.assert_called_once_with("shutdown", key, until=20, run=None)

    def test_targeted_off_already_shutdown(self):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        record = str(s.home / "ios.booted.test")
        entry = dict(owner=s.root, checkout=s.checkout_identity(), run=None, session="mine",
                     gate_token="same", until=20, boot="previous", runtime="ios", name="A", model="M")
        s.save(s.registry, {key: entry})
        s.gate.mkdir()
        s.save(s.gate / "holder", dict(token="same", kind="simulators", until=900))
        device = dict(state="Shutdown", name="A", deviceTypeIdentifier="M")
        s.inventory = Mock(return_value={key: ("ios", device)})
        s.sim = Mock()

        def request(action="off", target=key, locking="platform"):
            s.manual(action, "ios", record, target, "", locking)

        with self.assertRaises(ValueError):
            request("booted")
        with patch.object(s, "manual_session", return_value="other"), self.assertRaises(ValueError):
            request()
        with patch.dict(device, name="other"), self.assertRaises(ValueError):
            request()
        self.assertEqual(json.loads(s.registry.read_text())[key], entry)
        request(target="")
        request(target="")
        request(locking="off")
        self.assertEqual(json.loads(s.registry.read_text())[key],
                         {k: v for k, v in entry.items() if k != "boot"})
        with patch.dict(device, state="Booted"), self.assertRaises(ValueError):
            request()
        s.sim.assert_not_called()
        s.sp.run.assert_not_called()

    def test_targeted_and_manual(self):
        self.check_both_launches(False)

    def test_replaced_target_does_not_strand_a_verified_manual_launch(self):
        self.check_both_launches(True)

    def test_release_does_not_repeat_a_failed_targeted_shutdown(self):
        self.check_both_launches(True, releasing=True)

    def check_both_launches(self, restarted, releasing=False):
        s = self.s
        a, b = (f"00000000-0000-0000-0000-{x:012d}" for x in (1, 2))
        first, second = "2025-03-01T10:00:00Z", "2025-03-01T10:00:01Z"
        manual = s.home / "ios.booted.test"
        owner = dict(root=s.root, checkout=s.checkout_identity())
        lease = dict(checkout=s.checkout_identity(), run=None, session="mine")
        s.save(manual, dict(**owner, lease=lease, devices=[a], proof={a:first}))
        s.save(s.registry, {b:dict(owner=s.root, **lease, gate_token="same", until=20, boot=second)})
        s.gate.mkdir()
        s.save(s.gate / "holder", dict(token="same", kind="simulators", until=900))
        s.inventory = Mock(return_value={a:("ios", {"state":"Booted", "lastBootedAt":first}),
                                         b:("ios", {"state":"Booted", "lastBootedAt":second})})
        s.matches = Mock(return_value=True)
        s.ios_identity = lambda item, **kwargs: item[1]["lastBootedAt"]
        s.sim = Mock()
        if releasing:
            work = Path.cwd().stat()
            s.os.environ["REVIEW_RELEASING_COPY"] = json.dumps(
                s.checkout_identity() + [work.st_dev, work.st_ino])
            s.targeted_command = Mock(side_effect=AssertionError("duplicate attempt"))
            s.manual("off", "ios", str(manual), "", "", "off")
            s.targeted_command.assert_not_called()
            self.assertEqual(json.loads(s.registry.read_text())[b]["boot"], second)
            self.assertFalse(manual.exists())
            self.assertEqual(s.sp.run.call_args.args[0], ["xcrun", "simctl", "shutdown", a])
            return
        if restarted:
            s.inventory.return_value[b][1]["lastBootedAt"] = "2025-03-01T10:00:02Z"
            with self.assertRaisesRegex(ValueError, "not verified"):
                s.manual("off", "ios", str(manual), "", "", "off")
            s.sim.assert_not_called()
            self.assertEqual(json.loads(s.registry.read_text())[b]["boot"], second)
            self.assertFalse(manual.exists())
            self.assertEqual(s.sp.run.call_args.args[0], ["xcrun", "simctl", "shutdown", a])
            return
        s.manual("off", "ios", str(manual), "", "", "off")
        self.assertEqual(s.sim.call_args.args, ("shutdown", b))
        self.assertEqual(s.sp.run.call_args.args[0], ["xcrun", "simctl", "shutdown", a])
        self.assertFalse(manual.exists())
        self.assertNotIn("boot", json.loads(s.registry.read_text())[b])

    def test_old_manual_record_cannot_stop_a_separately_reserved_device(self):
        s = self.s
        record = s.home / "ios.booted.test"
        data = dict(devices=["reserved", "verified"], proof={"reserved":1, "verified":2})
        s.save(record, data)
        s.shutdown = Mock()
        with self.assertRaisesRegex(ValueError, "retry cleanup for reserved"):
            s.stop_recorded("ios", record, data, None, None, reserved={"reserved"})
        s.shutdown.assert_called_once_with("ios", "verified", 2, None, None, None)
        self.assertEqual(json.loads(record.read_text())["devices"], ["reserved"])

    def test_unreachable_reservation_reports_device_and_retry(self):
        import io
        from contextlib import redirect_stderr
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        entry = dict(owner=s.root, checkout=s.checkout_identity(), gate_token="same",
                     session="mine", since=1, until=20, boot="first")
        s.save(s.registry, {key: entry})
        s.gate.mkdir()
        s.save(s.gate / "holder", dict(token="same", kind="simulators", until=900))
        s.inventory = Mock(side_effect=OSError("service unavailable"))
        output = io.StringIO()
        with redirect_stderr(output):
            self.assertEqual(s.step("release", []), 1)
        self.assertIn(key, output.getvalue())
        self.assertIn("service unavailable", output.getvalue())
        self.assertIn("retry", output.getvalue())
        self.assertIn("retry", json.loads(s.registry.read_text())[key])

    def test_verified_restart_frees_slot_immediately(self):
        self.check_unverified_lease(True)

    def test_unverified_lease_expires_without_controlling_replacement(self):
        self.check_unverified_lease(False)

    def check_unverified_lease(self, restarted):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        entry = dict(owner=s.root, checkout=s.checkout_identity(), gate_token="same",
                     session="mine", since=1, until=20, boot=["ios","one","model","tag","2025-03-01T10:00:00Z"],
                     name="one", runtime="ios", model="model")
        s.save(s.registry, {key:entry})
        s.gate.mkdir()
        s.save(s.gate / "holder", dict(token="same", kind="simulators", until=900))
        s.sim = Mock()
        s.boot_tag = Mock(return_value="tag")
        item = ("ios", dict(udid=key, name="one", deviceTypeIdentifier="model", state="Booted"))
        s.inventory = Mock(return_value={})
        for state in ("absent", "missing"):
            if state == "missing":
                s.inventory.return_value = {key:item}
            self.assertEqual(s.step("release", []), 1)
            saved = json.loads(s.registry.read_text())[key]
            self.assertEqual(saved["boot"], entry["boot"])
            self.assertEqual(saved["owner"], s.root)
            self.assertIn("error", saved)
        if restarted:
            item[1]["lastBootedAt"] = "2025-03-01T10:00:01Z"
            self.assertEqual(s.step("release", []), 1)
        else:
            marker = s.home / "ios.run.old"
            marker.touch()
            saved["run"] = marker.name
            s.save(s.registry, {key:saved})
            s.time.time.return_value = 21
            # The same tag still identifies a possible cleanup, even after expiry.
            self.assertEqual(s.step("watch", []), 0)
            pending = json.loads(s.registry.read_text())[key]
            self.assertEqual(pending["boot"], entry["boot"])
            s.inventory.return_value = {}
            s.time.time.return_value = pending["retry"] + 1
            self.assertEqual(s.step("watch", []), 3)
            self.assertFalse(marker.exists())
        saved = json.loads(s.registry.read_text())[key]
        self.assertNotIn("owner", saved)
        self.assertEqual(saved["unresolved"]["boot"], entry["boot"])
        self.assertFalse(s.gate.exists())
        s.sim.assert_not_called()

    def test_only_a_later_boot_can_replace_an_unreadable_tag(self):
        s = self.s
        s.sim = Mock()
        s.boot_tag = Mock(return_value="")
        key = "00000000-0000-0000-0000-000000000001"
        original = "2025-03-01T10:00:00Z"
        for saved, observed in ((original, "bad"), ("bad", original),
                                (original, "2025-02-30T12:00:00Z"),
                                (original, "2025-03-01T12:00:00"),
                                (original, "2025-03-01T11:00:00+02:00"),
                                (original, "2025-03-01T10:00:00.000Z")):
            with self.subTest(saved=saved, observed=observed):
                entry = dict(name="one", runtime="ios", model="model",
                             boot=["ios", "one", "model", "tag", saved])
                item = ("ios", dict(udid=key, name="one", deviceTypeIdentifier="model",
                                    state="Booted", lastBootedAt=observed))
                with self.assertRaises(OSError):
                    s.relinquish(key, entry, {key: item})
                s.sim.assert_not_called()

    def test_empty_tag_with_process_identity_keeps_the_watchers_retry(self):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        item = ("ios", dict(udid=key, name="one", deviceTypeIdentifier="model",
                            state="Booted", dataPath="/test"))
        s.sp.check_output.return_value = (
            "42 Sat Mar 1 10:00:00 2025 launchd_sim /test/var/run/launchd_bootstrap.plist")
        s.inventory = Mock(return_value={key: item})
        s.sim = Mock()
        s.boot_tag = Mock(side_effect=["", "tag"])
        proof = s.ios_identity(item, tag="tag")
        entry = dict(owner=s.root, checkout=s.checkout_identity(), gate_token="same",
                     session="mine", since=1, until=9, boot=proof,
                     name="one", runtime="ios", model="model")
        s.save(s.registry, {key: entry})
        s.gate.mkdir()
        s.save(s.gate / "holder", dict(token="same", kind="simulators", until=900))
        self.assertEqual(s.step("watch", []), 0)
        pending = json.loads(s.registry.read_text())[key]
        self.assertEqual(pending["boot"], proof)
        s.sim.assert_not_called()
        s.time.time.return_value = pending["retry"] + 1
        self.assertEqual(s.step("watch", []), 3)
        s.sim.assert_called_once_with("shutdown", key, until=None, run=None)

    def test_incomparable_boot_proofs_require_a_different_tag_to_retire(self):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        s.sim = Mock()
        s.sp.check_output.return_value = (
            "42 Sat Mar 1 10:00:00 2025 launchd_sim /test/var/run/launchd_bootstrap.plist")
        base = dict(udid=key, name="one", deviceTypeIdentifier="model", state="Booted")
        dated = dict(base, lastBootedAt="2025-03-01T10:00:00Z")
        process = dict(base, dataPath="/test")
        for saved, current in ((dated, process), (process, dated), (dated, base), (process, base)):
            with self.subTest(saved=saved, current=current):
                proof = s.ios_identity(("ios", saved), tag="tag")
                entry = dict(name="one", runtime="ios", model="model", boot=proof)
                s.boot_tag = Mock(side_effect=["tag", "foreign"])
                devices = {key: ("ios", current)}
                with self.assertRaises(OSError):
                    s.relinquish(key, entry, devices)
                with self.assertRaises(s.ReplacedLaunch):
                    s.relinquish(key, entry, devices)
                s.sim.assert_not_called()

    def test_matching_malformed_timestamps_cannot_authorize_shutdown(self):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        s.sim = Mock()
        s.verify_launch_owner = Mock()
        s.boot_tag = Mock(return_value="tag")
        item = ("ios", dict(udid=key, name="one", deviceTypeIdentifier="model",
                            state="Booted", lastBootedAt="bad"))
        entry = dict(name="one", runtime="ios", model="model", owner=s.root, until=20,
                     boot=["ios", "one", "model", "tag", "bad"])
        with self.assertRaises(OSError):
            s.relinquish(key, entry, {key: item})
        s.sim.assert_not_called()

    def test_missing_and_changed_proof(self):
        s = self.s
        data = {"devices":["wanted"], "proof":{"wanted":"old"}}
        record = s.home / "ios.booted.test"
        s.save(record, data)
        for details in ({"state":"Booted"}, {"udid":"wanted", "state":"Booted", "lastBootedAt":"2025-03-01T10:00:01Z"}):
            s.inventory = Mock(return_value={"wanted": ("ios", details)})
            with self.assertRaises(ValueError):
                s.stop_recorded("ios", record, data, 20, None)
            self.assertEqual(json.loads(record.read_text()), data)
            s.sp.run.assert_not_called()

    def test_bad_inventory_cannot_discard_evidence(self):
        s = self.s
        data = {"devices":["wanted"], "proof":{"wanted":"old"}}
        record = s.home / "ios.booted.test"
        s.save(record, data)
        s.inventory = Mock(side_effect=json.JSONDecodeError("bad", "", 0))
        with self.assertRaises(ValueError):
            s.stop_recorded("ios", record, data, 20, None)
        self.assertEqual(json.loads(record.read_text())["devices"], ["wanted"])
        s.sp.run.assert_not_called()

    def test_manual(self):
        self.mixed("manual")

    def test_release(self):
        self.mixed("now")


if __name__ == "__main__":
    unittest.main()
