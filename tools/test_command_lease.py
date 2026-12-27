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
        self.root = Path(tmp.name)
        env = patch.dict(os.environ, {"DEVICE_LOCK_DIR": tmp.name, "CODEX_SESSION_ID": "one"}, clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.holder = self.root / "ios.lock/holder"
        self.holder.parent.mkdir()
        self.now = 100
        self.entry = dict(kind="agent", root=str(Path.cwd()), pid=8, pid_started="first",
                          checkout=["git", 1, 2], since=80, until=130,
                          session=hashlib.sha256(json.dumps(["one", None, None]).encode()).hexdigest())
        self.publish()

    def publish(self, **fields):
        self.entry.update(fields)
        self.holder.write_text(json.dumps(self.entry))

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
        import subprocess
        import signal
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now), patch("time.sleep"), \
                patch("subprocess.Popen") as start, patch("os.killpg") as kill:
            child = start.return_value
            child.pid = 1234
            child.returncode = None
            child.stderr = child.stdout = None
            def waiting(timeout=None):
                if timeout is None:
                    return -15
                self.publish(pid=42, since=99)
                raise subprocess.TimeoutExpired("stub", timeout)
            child.wait.side_effect = waiting
            result = device_time.run("A", ["xcrun", "simctl", "uninstall", "A", "test.app"])
            self.assertEqual(result, 75)
            self.assertTrue(start.call_args.kwargs["start_new_session"])
            self.assertEqual([call.args for call in kill.call_args_list],
                             [(1234, signal.SIGTERM), (1234, signal.SIGKILL)])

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

    def test_gate_handoff(self):
        import command_lease
        args = ["adb", "-s", "emulator-5554", "shell", "true"]
        self.holder = self.root / "android.lock/holder"
        self.holder.parent.mkdir()
        self.publish(kind="run", checkout=None, session=None)
        with patch("time.time", return_value=self.now), patch.dict(os.environ, REVIEW_COMMAND_GATE="8:first"):
            verify = command_lease.guard("emulator-5554", args)
            verify()
            self.publish(pid_started="replacement")
            with self.assertRaises(command_lease.Lost):
                verify()

    def test_command_finishes_during_transfer(self):
        with patch("simulators.checkout_identity", return_value=self.entry["checkout"]), \
                patch("time.time", return_value=self.now), patch("subprocess.Popen") as start:
            child = start.return_value
            child.stderr = child.stdout = None
            child.returncode = 0
            args = ["xcrun", "simctl", "uninstall", "A", "test.app"]
            child.wait.return_value = 0
            self.assertEqual(device_time.run("A", args), 0)
            child.wait.side_effect = lambda **_: self.publish(pid=9) or 0
            self.assertEqual(device_time.run("A", args), 75)

    def test_inventory_and_normal_failure(self):
        with patch("subprocess.Popen") as start:
            start.return_value.wait.return_value = 1
            start.return_value.returncode = 1
            self.assertEqual(device_time.run("A", ["xcrun", "simctl", "list", "devices"]), 1)
            start.assert_called_once()


if __name__ == "__main__":
    unittest.main()
