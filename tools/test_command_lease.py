"""Small offline checks of the timer. No command may reach an installed device tool."""
import hashlib
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'templates/review/lib'))
import device_time


class Commands(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        env = patch.dict(os.environ, {"DEVICE_LOCK_DIR": tmp.name, "CODEX_SESSION_ID": "one"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        cwd = patch("pathlib.Path.cwd", return_value=self.root)
        cwd.start()
        self.addCleanup(cwd.stop)
        self.holder = self.root / "ios.lock/holder"
        self.holder.parent.mkdir()
        self.now = 100
        info = self.root.stat()
        self.entry = dict(kind="agent", root=str(Path.cwd()), pid=8, pid_started="first",
                          checkout=[str(self.root), info.st_dev, info.st_ino], since=80, until=130,
                          session=hashlib.sha256(json.dumps(["one", None, None]).encode()).hexdigest())
        self.publish()

    def publish(self, **fields):
        self.entry.update(fields)
        self.holder.write_text(json.dumps(self.entry))

    def test_finished_launcher_drains_only_its_final_log(self):
        import watch_ios
        base = self.root / "ios"
        log = base.with_suffix(".log")
        log.write_bytes(b"x" * 65535 + b"\nlast")
        observed = []

        def append(line, **kwargs):
            observed.append(line)
            if len(observed) > 2:
                self.fail("monitor followed a surviving writer after the launcher exited")
            with log.open("ab") as writer:
                writer.write(b"\nlate\n")

        with patch.object(watch_ios.LaunchFailures, "observe", side_effect=append), \
                patch.object(watch_ios.os, "getppid", return_value=42):
            watch_ios.watch(42, 0, base, "test", 0)
        self.assertEqual(len(observed), 2)
        self.assertEqual(observed[-1], b"last")

    def test_wrong_address_never_runs(self):
        with patch("subprocess.Popen", side_effect=AssertionError("started wrong device")):
            result = device_time.run("A", ["xcrun", "simctl", "uninstall", "B", "example.test"])
            self.assertEqual(result, 75)

    def test_transfer_and_renewal(self):
        import command_lease
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now):
            check = command_lease.guard("A", ["xcrun", "simctl", "uninstall", "A", "example.test"])
            check()
            self.publish(until=250)
            check()
            self.publish(pid=9, since=99, session=hashlib.sha256(
                json.dumps(["two", None, None]).encode()).hexdigest())
            with self.assertRaises(command_lease.Lost):
                check()
            with patch.dict(os.environ, CODEX_SESSION_ID="two"):
                successor = command_lease.guard("A", ["xcrun", "simctl", "uninstall", "A", "example.test"])
                successor()
                self.publish(until=99)
                with self.assertRaises(command_lease.Lost):
                    successor()

    def test_loss_stops_only_the_child_we_started(self):
        import signal
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now), patch("time.sleep"), \
                patch("subprocess.Popen") as start, patch("os.killpg") as kill, \
                patch("command_lease.exit_notice") as notice:
            child = start.return_value
            child.pid = 1234
            child.returncode = None
            child.stderr = child.stdout = None
            def waiting(timeout):
                self.publish(pid=42, since=99)
                return False
            notice.return_value.side_effect = waiting
            result = device_time.run("A", ["xcrun", "simctl", "uninstall", "A", "test.app"])
            self.assertEqual(result, 75)
            self.assertTrue(start.call_args.kwargs["start_new_session"])
            self.assertEqual([call.args for call in kill.call_args_list],
                             [(1234, signal.SIGTERM), (1234, signal.SIGKILL)])

    def test_transfer_during_final_wait_takes_precedence_over_timeout(self):
        marker = self.root / "interruption"
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now), patch("time.sleep"), \
                patch("time.monotonic", side_effect=lambda: self.now), \
                patch.dict(os.environ, E2E_LAUNCH_FAILURE=str(marker), DEVICE_COMMAND_TIMEOUT="1"), \
                patch("subprocess.Popen") as start, patch("os.killpg"), \
                patch("command_lease.exit_notice") as notice:
            child = start.return_value
            child.pid = 1234
            child.returncode = child.stdout = child.stderr = None

            def transfer(timeout):
                self.publish(session="other")
                self.now += 1
                return False

            notice.return_value.side_effect = transfer
            result = device_time.run("A", ["xcrun", "simctl", "uninstall", "A", "app"])
            self.assertEqual(result, 75)
            self.assertEqual(marker.read_text().strip(), "A: session changed")

    def test_targeted_transfer_keeps_old_commands_out(self):
        import command_lease
        ticket = self.root / "simulators.json"
        ticket.write_text(json.dumps({"A":dict(self.entry, gate_token="first", boot=["original"], owner=str(Path.cwd()))}))
        self.publish(kind="simulators", token="first")
        args = ["xcrun", "simctl", "uninstall", "A", "example.test"]
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now):
            verify = command_lease.guard("A", args)
            verify()
            entries = json.loads(ticket.read_text())
            entries["A"]["boot"] = ["rebooted"]
            ticket.write_text(json.dumps(entries))
            with self.assertRaises(command_lease.Lost):
                verify()
            self.publish(token="next")
            with self.assertRaises(command_lease.Lost):
                verify()
            with self.assertRaises(command_lease.Lost):
                command_lease.guard("A", args)

    def test_attempt_must_still_belong_to_live_run(self):
        import command_lease
        import fcntl
        import simulators
        name = "ios.run.test"
        marker = self.root / name
        group = self.root / (name + ".group")
        marker.touch()
        group.write_text(json.dumps({"attempt": True, "group": os.getpid()}))
        self.publish(kind="simulators", token="first")
        args = ["xcrun", "simctl", "uninstall", "A", "example.test"]
        try:
            previous = os.dup(9)
        except OSError:
            previous = None
            placeholder = os.open(os.devnull, os.O_RDONLY)
            if placeholder != 9:
                os.dup2(placeholder, 9)
                os.close(placeholder)
        try:
            with marker.open() as gate, group.open() as worker, \
                    patch.dict(os.environ, REVIEW_COMMAND_RUN=name, E2E_ATTEMPT=group.name), \
                    patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                    patch("time.time", return_value=self.now):
                fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                fcntl.flock(worker, fcntl.LOCK_EX | fcntl.LOCK_NB)
                os.dup2(worker.fileno(), 9)
                os.lseek(9, 137, os.SEEK_SET)
                ticket = self.root / "simulators.json"
                entry = dict(self.entry, gate_token="first", boot=["original"], run=name,
                             owner=str(Path.cwd()), descriptor=simulators.descriptor_identity())
                ticket.write_text(json.dumps({"A": entry}))
                verify = command_lease.guard("A", args)
                verify()
                self.assertFalse(simulators.owns_run(name, self.root))
                fcntl.flock(gate, fcntl.LOCK_UN)
                with self.assertRaises(command_lease.Lost):
                    verify()
                fcntl.flock(gate, fcntl.LOCK_EX | fcntl.LOCK_NB)
                os.lseek(9, 138, os.SEEK_SET)
                with self.assertRaises(command_lease.Lost):
                    verify()
                os.lseek(9, 137, os.SEEK_SET)
                with patch.dict(os.environ, E2E_ATTEMPT="ios.run.other.group"):
                    with self.assertRaises(command_lease.Lost):
                        verify()
                fcntl.flock(worker, fcntl.LOCK_UN)
                with self.assertRaises(command_lease.Lost):
                    verify()
                fcntl.flock(worker, fcntl.LOCK_EX | fcntl.LOCK_NB)
                verify()
                group.unlink()
                group.write_text(json.dumps({"attempt": True, "group": os.getpid()}))
                with self.assertRaises(command_lease.Lost):
                    verify()
        finally:
            if previous is None:
                os.close(9)
            else:
                os.dup2(previous, 9)
                os.close(previous)

    def test_harness_changes_to_registered_submodule(self):
        import command_lease
        sub = self.root / "android app"
        sub.mkdir()
        (sub / ".git").write_text("gitdir: ../.git/modules/android app")
        self.holder = self.root / "android.lock/holder"
        self.holder.parent.mkdir()
        self.publish(kind="run", checkout=None, session=None)
        args = ["adb", "-s", "A", "get-state"]
        with patch.dict(os.environ, REVIEW_COMMAND_GATE="8:first", REVIEW_COMMAND_ROOT=str(self.root)), \
                patch("time.time", return_value=self.now), patch("subprocess.check_output") as git, \
                patch("command_lease.watch_process", return_value=lambda: True):
            command_lease.guard("A", args)()
            git.assert_not_called()
            with patch("subprocess.Popen", side_effect=AssertionError("started wrong emulator")):
                for target in (["-s", "B"], ["-s", "A", "-s", "B"]):
                    with self.assertRaises(ValueError):
                        device_time.run("A", ["adb", *target, "get-state"])
            with patch("pathlib.Path.cwd", return_value=self.root.parent), self.assertRaises(command_lease.Lost):
                command_lease.guard("A", args)
            with patch("pathlib.Path.cwd", return_value=sub):
                git.return_value = str(self.root) + "\n"
                verify = command_lease.guard("A", args)
                verify()
                self.assertEqual(git.call_count, 1)
                git.return_value = ""
                with self.assertRaises(command_lease.Lost):
                    command_lease.guard("A", args)
                self.publish(pid=42)
                with self.assertRaises(command_lease.Lost):
                    verify()

    def test_gate_handoff(self):
        import command_lease
        args = ["adb", "-s", "emulator-5554", "shell", "true"]
        self.holder = self.root / "android.lock/holder"
        self.holder.parent.mkdir()
        self.publish(kind="run", checkout=None, session=None)
        with patch("time.time", return_value=self.now), patch.dict(os.environ, REVIEW_COMMAND_GATE="8:first"), \
                patch("command_lease.watch_process", return_value=lambda: True):
            verify = command_lease.guard("emulator-5554", args)
            verify()
            self.publish(pid_started="replacement")
            with self.assertRaises(command_lease.Lost):
                verify()

    def test_transfer_on_leader_exit_stops_surviving_worker(self):
        self.check_survivor(["xcrun", "simctl", "uninstall", "A", "app"])

    def test_transfer_with_inherited_output_stops_surviving_worker(self):
        self.check_survivor(["adb", "-s", "A", "shell", "am", "instrument", "app"])

    def check_survivor(self, args):
        import command_lease
        fake = self.root / args[0]
        fake.write_text("#!" + sys.executable + "\n" + """
import os, signal, time
from pathlib import Path
home = Path(os.environ["DEVICE_LOCK_DIR"])
read, write = os.pipe()
if os.fork():
    os.close(write)
    os.read(read, 1)
    (home / "transferred").touch()
    os._exit(0)
def stopped(*args):
    (home / "stopped").touch()
    os._exit(0)
signal.signal(signal.SIGTERM, stopped)
os.write(write, b"x")
time.sleep(2)
""")
        fake.chmod(0o700)

        def verify():
            if (self.root / "transferred").exists():
                raise command_lease.Lost("session changed")

        with patch("command_lease.guard", return_value=verify), patch.dict(os.environ, PATH=str(self.root)):
            self.assertEqual(device_time.run("A", args), 75)
        self.assertTrue((self.root / "stopped").exists())

    def test_command_finishes_during_transfer(self):
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now), patch("subprocess.Popen") as start, \
                patch("command_lease.exit_notice") as notice:
            child = start.return_value
            child.stderr = child.stdout = None
            child.returncode = 0
            args = ["xcrun", "simctl", "uninstall", "A", "test.app"]
            child.wait.return_value = 0
            self.assertEqual(device_time.run("A", args), 0)
            notice.return_value.side_effect = lambda timeout: self.publish(pid=9) or True
            self.assertEqual(device_time.run("A", args), 75)

    def test_booted_rechecks_ownership_after_device_reply(self):
        import simulators as sim
        for platform, key in (("android", "emulator-5554"), ("ios", "12345678-1234-1234-1234-123456789012")):
            holder = self.root / (platform + ".lock/holder")
            holder.parent.mkdir(exist_ok=True)
            record = self.root / (platform + ".booted.test")
            lease = {k: self.entry[k] for k in ("pid", "pid_started", "since", "session")}
            launch = {"boot": "first", "tag": "original"}
            ios = ("runtime", dict(udid=key, state="Booted", lastBootedAt="first"))
            proof = launch if platform == "android" else sim.ios_identity(ios, tag=launch["tag"])
            saved = dict(root=str(self.root), checkout=self.entry["checkout"], lease=lease,
                         devices=[key], proof={key: proof})
            for change in ("valid", "expiry", "transfer", "reboot", "tag", "renewal", "replacement", "handoff",
                           "invalid deadline"):
                record.write_text(json.dumps(saved))
                with self.subTest(platform=platform, change=change):
                    holder.write_text(json.dumps(self.entry))
                    self.now = 100
                    def reply(_):
                        if change == "expiry":
                            self.now = self.entry["until"]
                        if change == "renewal":
                            holder.write_text(json.dumps(dict(self.entry, until=180)))
                            self.now = 140
                        if change == "invalid deadline":
                            holder.write_text(json.dumps(dict(self.entry, until=None)))
                            self.now = 140
                        if change == "handoff":
                            record.write_text(json.dumps(dict(saved, devices=[], proof={})))
                        if change == "replacement":
                            holder.write_text(json.dumps(dict(self.entry, since=110)))
                        if change == "transfer":
                            holder.write_text(json.dumps(dict(self.entry, session="other")))
                        stamp = "second" if change == "reboot" else "first"
                        if platform == "android":
                            return dict(launch, boot=stamp, tag=tag)
                        return {key: (ios[0], dict(ios[1], lastBootedAt=stamp))}
                    tag = "other" if change == "tag" else launch["tag"]
                    with patch.multiple(sim, home=self.root, root=str(self.root),
                                        registry=self.root / "simulators.json",
                                        android_launch=reply, device_inventory=reply), \
                            patch.object(sim, "boot_tag", return_value=tag), \
                            patch.object(sim, "checkout_identity", return_value=self.entry["checkout"]), \
                            patch("time.time", side_effect=lambda: self.now), \
                            patch("subprocess.Popen", side_effect=AssertionError("unexpected device call")):
                        args = ("booted", platform, record, key, "", "platform")
                        if change in ("valid", "renewal"):
                            sim.manual(*args)
                        else:
                            with self.assertRaises(ValueError):
                                sim.manual(*args)
                        after = dict(saved, devices=[], proof={}) if change == "handoff" else saved
                        self.assertEqual(json.loads(record.read_text()), after)

    def test_manual_destination(self):
        import command_lease
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now):
            args = ["xcodebuild", "test-without-building", "-destination"]
            command_lease.guard("A", args + ["id=A"])()
            for different in (["id=B"], ["id=A", "-destination", "id=B"], ["name=A"],
                              ["id=B,id=A"], ["name=Phone,id=A"], ["id=A,name=B"]):
                with self.assertRaises(command_lease.Lost):
                    command_lease.guard("A", args + different)

    def test_default_project_requires_a_hold(self):
        import command_lease
        self.holder.unlink()
        with patch("command_lease.project_root", return_value=self.root):
            with self.assertRaisesRegex(command_lease.Lost, "no current platform hold"):
                command_lease.guard("A", ["xcrun", "simctl", "uninstall", "A", "app"])

    def test_description_of_multiple_destinations_is_not_a_device(self):
        with patch("command_lease.setting", return_value="off"), \
                patch("subprocess.Popen", side_effect=AssertionError("launched two devices")):
            args = ["xcodebuild", "test-without-building", "-destination", "id=A", "-destination", "id=B"]
            self.assertEqual(device_time.run("iOS candidates: A, B", args), 75)

    def test_same_name_different_runtime(self):
        import command_lease
        args = ["xcodebuild", "test", "-destination", "name=Phone,OS=18",
                "-destination", "name=Phone,OS=19"]
        with self.assertRaisesRegex(command_lease.Lost, "single destination"):
            command_lease.guard("Phone", args)
        self.holder.unlink()
        with patch("command_lease.setting", return_value="off"):
            with self.assertRaisesRegex(command_lease.Lost, "single destination"):
                command_lease.guard("Phone", args)
            self.assertIsNone(command_lease.guard("Phone", args[:4]))

    def test_worktree_pointer_changed_while_original_metadata_still_exists(self):
        import command_lease
        marker = self.root / ".git"
        marker.write_text("gitdir: old")
        self.publish(root=str(self.root))
        with patch("command_lease.project_root", return_value=self.root), patch("time.time", return_value=100), \
                patch("simulators.checkout_identity", return_value=self.entry["checkout"]) as lookup:
            verify = command_lease.guard("A", ["xcrun", "simctl", "uninstall", "A", "app"])
            verify()
            marker.write_text("gitdir: new")
            with self.assertRaisesRegex(command_lease.Lost, "directory changed"):
                verify()
            lookup.assert_called_once()

    def test_multiple_candidates_are_not_one_reservation(self):
        import command_lease
        args = ["xcodebuild", "test", "-destination", "id=A", "-destination", "id=B"]
        with self.assertRaisesRegex(command_lease.Lost, "single destination"):
            command_lease.guard("iOS candidates: A, B", args)

    def test_wrong_unmanaged_destination(self):
        import command_lease
        self.holder.unlink()
        with patch("command_lease.setting", return_value="off"):
            with self.assertRaisesRegex(command_lease.Lost, "different test destination"):
                command_lease.guard("A", ["xcodebuild", "test", "-destination", "id=B"])

    def test_gate_cannot_take_manual_reservation(self):
        import command_lease
        self.publish(kind="simulators")
        with patch.dict(os.environ, REVIEW_COMMAND_GATE="8:first"), patch("time.time", return_value=100):
            with self.assertRaisesRegex(command_lease.Lost, "unexpected platform owner"):
                command_lease.guard("A", ["xcrun", "simctl", "uninstall", "A", "example.test"])

    def test_checkout_replaced_at_same_path(self):
        import command_lease
        meta = self.root / "metadata"
        meta.mkdir()
        info = meta.stat()
        self.publish(checkout=[str(meta), info.st_dev, info.st_ino])
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), patch("time.time", return_value=100):
            verify = command_lease.guard("A", ["xcrun", "simctl", "uninstall", "A", "example.test"])
            meta.rename(self.root / "previous")
            meta.mkdir()
            with self.assertRaisesRegex(command_lease.Lost, "checkout changed"):
                verify()

    def test_kernel_reports_child_exit(self):
        import command_lease
        import subprocess
        from contextlib import ExitStack
        # The pipe keeps the child alive until the monitor is ready.
        with ExitStack() as stack, subprocess.Popen(
                [sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE) as child:
            with patch("subprocess.check_output", return_value="stamp"):
                alive = command_lease.watch_process(child.pid, "stamp", stack)
                self.assertTrue(alive())
                child.stdin.close()
                child.wait(timeout=3)
                self.assertFalse(alive())

    def test_parent_exit_ends_manual_session(self):
        import command_lease
        self.publish(session=[os.getppid(), "stamp"])
        live = True
        with patch.dict(os.environ, {"DEVICE_LOCK_DIR": str(self.root)}, clear=True), \
                patch("time.time", return_value=100), patch("subprocess.check_output", return_value="stamp") as ps, \
                patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("command_lease.watch_process", return_value=lambda: live) as watch:
            verify = command_lease.guard("A", ["xcrun", "simctl", "uninstall", "A", "example.test"])
            verify()
            live = False
            with self.assertRaisesRegex(command_lease.Lost, "owner process ended"):
                verify()
            watch.assert_called_once_with(os.getppid(), "stamp", None)
            self.assertEqual(ps.call_count, 1)

    def test_subdirectory_discovers_project_hold(self):
        import command_lease
        root = self.root / "project"
        (root / ".review").mkdir(parents=True)
        (root / ".review/land.conf").write_text("DEVICE_LOCK_DIR=..\n")
        (root / "sub").mkdir()
        self.publish(root=str(root))
        with patch.dict(os.environ, DEVICE_LOCK_DIR=""), patch("pathlib.Path.cwd", return_value=root / "sub"), \
                patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now):
            args = ["xcrun", "simctl", "uninstall", "A", "test.app"]
            command_lease.guard("A", args)()
            self.publish(session="other")
            with self.assertRaises(command_lease.Lost):
                command_lease.guard("A", args)

    def test_process_identity_has_deadline(self):
        import subprocess
        import simulators
        with patch.dict(os.environ, {"REVIEW_DEVICE_CALLER": "42"}, clear=True), \
                patch("subprocess.check_output", side_effect=subprocess.TimeoutExpired("ps", 3)) as ps:
            with self.assertRaises(subprocess.TimeoutExpired):
                simulators.manual_session()
            self.assertGreater(ps.call_args.kwargs["timeout"], 0)

    def test_busy_stream_checks_by_time_and_at_exit(self):
        from types import SimpleNamespace
        with patch("subprocess.Popen") as start, patch("command_lease.guard") as guard, \
                patch("command_lease.exit_notice"), patch("selectors.DefaultSelector") as selector, \
                patch("time.monotonic", return_value=10), \
                patch("os.read", return_value=b"log\n"), patch("os.write", return_value=4) as output:
            child = start.return_value
            child.returncode = child.wait.return_value = 1
            key = SimpleNamespace(fd=9, fileobj=child.stdout)
            stream = selector.return_value.__enter__.return_value
            stream.select.side_effect = [[(key, 1)]] * 100 + [[], []]
            args = ["adb", "-s", "A", "shell", "am", "instrument", "example.test"]
            self.assertEqual(device_time.run("A", args), 1)
            self.assertEqual(output.call_count, 100)
            self.assertEqual(guard.return_value.call_count, 3)

    def test_transfer_during_checkout_prevents_launch(self):
        def transfer(**kwargs):
            self.publish(session="other")
            return self.entry["checkout"]
        with patch("simulators.checkout_identity", side_effect=transfer), patch("time.time", return_value=100), \
                patch("subprocess.Popen", side_effect=AssertionError("started after transfer")):
            self.assertEqual(device_time.run("A", ["xcrun", "simctl", "uninstall", "A", "app"]), 75)

    def test_dedicated_device_ignores_unrelated_platform_holder(self):
        import command_lease
        self.publish(root="/other", session="other")
        with patch("command_lease.setting", return_value="off"):
            args = ["xcrun", "simctl", "uninstall", "A", "app"]
            self.assertIsNone(command_lease.guard("A", args))
            test = ["xcodebuild", "test-without-building"]
            with self.assertRaises(command_lease.Lost):
                command_lease.guard("A", test)
            self.assertIsNone(command_lease.guard("A", test + ["-destination", "id=A"]))
            (self.root / "simulators.json").write_text('{"A":{}}')
            with self.assertRaises(command_lease.Lost):
                command_lease.guard("A", args)

    def test_dedicated_mode_cannot_address_reserved_device_by_alias(self):
        import command_lease
        ticket = self.root / "simulators.json"
        ticket.write_text(json.dumps({"ABCD": {"name": "Shared phone", "owner": "/other"}}))
        with patch("command_lease.setting", return_value="off"):
            for label in ("Shared phone", "shared PHONE", "abcd"):
                commands = [["xcrun", "simctl", "uninstall", label, "app"],
                            ["xcodebuild", "test-without-building", "-destination", "name=" + label]]
                for command in commands:
                    with self.subTest(command=command), self.assertRaises(command_lease.Lost):
                        command_lease.guard(label, command)
            with self.assertRaises(command_lease.Lost):
                command_lease.guard("OTHER", ["xcodebuild", "test-without-building"])
            dedicated = ["xcodebuild", "test", "-destination", "platform=iOS Simulator,id=OTHER"]
            self.assertIsNone(command_lease.guard("OTHER", dedicated))

    def test_multiple_devices_never_launch(self):
        with patch("subprocess.Popen", side_effect=AssertionError("unexpected erase")):
            for operation in ("erase", "pair"):
                self.assertEqual(device_time.run("A", ["xcrun", "simctl", operation, "A", "B"]), 75)

    def test_simctl_option_values_are_not_devices(self):
        import command_lease
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), patch("time.time", return_value=100):
            args = ["xcrun", "simctl", "launch"]
            command_lease.guard("A", args + ["--stdout", "/tmp/log", "--stderr=out", "A", "app"])()
            for flags in (["--stdout", "A"], ["--stderr", "A"], ["--unknown"]):
                with self.assertRaises(command_lease.Lost):
                    command_lease.guard("A", args + flags + ["B", "app"])

    def test_blocked_output_cannot_hide_transfer(self):
        self.blocked_output("3", 75)

    def test_blocked_output_keeps_original_timeout(self):
        self.blocked_output(".35", 124)

    def blocked_output(self, limit, expected):
        import contextlib
        import time
        fake = self.root / "adb"
        fake.write_text("#!" + sys.executable + "\n" + """
import os, time
from pathlib import Path
os.write(1, b'log\\n')
time.sleep(.25)
if os.environ["TRANSFER"] == "yes":
    (Path(os.environ["DEVICE_LOCK_DIR"]) / 'android.lock/holder').unlink()
time.sleep(5)
""")
        fake.chmod(0o700)
        self.holder = self.root / "android.lock/holder"
        self.holder.parent.mkdir()
        self.publish(until=9999999999)
        read, write = os.pipe()
        self.addCleanup(os.close, read)
        with os.fdopen(write, "wb", buffering=0) as out, contextlib.redirect_stdout(out), \
                patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch.dict(os.environ, PATH=str(self.root), DEVICE_IDLE_TIMEOUT=limit,
                           TRANSFER="yes" if expected == 75 else "no"):
            os.set_blocking(write, False)
            while out.write(b"x" * 4096):
                pass
            os.set_blocking(write, True)
            started = time.monotonic()
            result = device_time.run("A", ["adb", "-s", "A", "shell", "am", "instrument", "app"])
            self.assertEqual(result, expected)
            elapsed = time.monotonic() - started
            self.assertLess(elapsed, 3)
            if expected == 124:
                self.assertGreaterEqual(elapsed, float(limit))

    def test_running_stub_loses_reservation(self):
        import command_lease
        import shutil
        # A local executable updates only its synthetic reservation. No real device
        # executable is in the timer's search path.
        fake = self.root / "xcrun"
        fake.write_text("#!" + sys.executable + "\n" + """
import json, os, time
from pathlib import Path
holder = Path(os.environ["DEVICE_LOCK_DIR"]) / 'ios.lock/holder'
data = json.loads(holder.read_text())
data.update(session="new session", since=data["since"] + 1)
other = holder.with_suffix('.next')
other.write_text(json.dumps(data))
other.replace(holder)
time.sleep(4)
holder.with_suffix('.late').touch()
""")
        fake.chmod(0o700)
        self.publish(until=9999999999)
        marker = self.root / "ios.launch-failure"
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch.dict(os.environ, PATH=str(self.root), DEVICE_COMMAND_TIMEOUT="3",
                           E2E_LAUNCH_FAILURE=str(marker)):
            self.assertEqual(shutil.which("xcrun"), str(fake))
            args = ["xcrun", "simctl", "uninstall", "A", "example.test"]
            self.assertEqual(device_time.run("A", args), 75)
            self.assertFalse(self.holder.with_suffix(".late").exists())
            self.assertEqual(marker.read_text().strip(), "A: session changed")
            with self.assertRaises(command_lease.Lost):
                command_lease.guard("A", args)

    def test_inventory_and_normal_failure(self):
        with patch("subprocess.Popen") as start:
            start.return_value.wait.return_value = 1
            start.return_value.returncode = 1
            self.assertEqual(device_time.run("A", ["xcrun", "simctl", "list", "devices"]), 1)
            start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
