"""Simulate lease transfer during a watch. Never start a device."""
import importlib.util
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch, Mock

LIB = Path(__file__).resolve().parents[1] / "templates/review/lib"


def reservation_functions():
    """Load the real helpers together so a missing dependency cannot mimic a refusal."""
    import shlex
    return 'source ' + shlex.quote(str(LIB / 'common.sh')) + ' || exit 99\n'


def fake_driver():
    return Mock(SubprocessError=subprocess.SubprocessError, TimeoutExpired=subprocess.TimeoutExpired)


class Handoff(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        spec = importlib.util.spec_from_file_location("simulators", LIB / "simulators.py")
        self.s = s = importlib.util.module_from_spec(spec)
        with patch.object(sys, "argv", ["test", tmp.name]):
            with patch.object(sys, "path", [str(LIB), *sys.path]):
                spec.loader.exec_module(s)
        # Importing the CLI as a module must never use the caller's checkout for locks.
        s.home = Path(tmp.name).resolve()
        s.gate = s.home / "ios.lock"
        s.registry = s.home / 'simulators.json'
        self.holder = s.home / "android.lock/holder"
        self.holder.parent.mkdir()
        self.record = s.home / "android.booted.test"
        self.lease = dict(pid=42, pid_started="then", since=1, session="one")
        self.initial = dict(root=s.root, checkout=["same"],
                            kind="agent", until=12, **self.lease)
        s.manual_session = Mock(return_value="one")
        self.token = b"a"*64
        self.initial["watch_key"] = s.hashlib.sha256(self.token).hexdigest()
        self.expected = s.watch_id(self.initial, self.lease, {"emulator-5554": "old"})
        s.save(self.holder, self.initial)
        s.save(self.record, dict(root=s.root, checkout=["same"], lease=self.lease,
                                 devices=["emulator-5554"], proof={"emulator-5554":"old"}))
        s.checkout_identity = Mock(return_value=["same"])
        self.runner_gone = s.runner_gone
        s.runner_gone = Mock(return_value=True)
        self.shutdown = s.shutdown
        s.shutdown = Mock()
        s.time = Mock()
        self.now = 11
        s.time.time.side_effect = lambda: self.now
        s.time.monotonic.side_effect = lambda: self.now
        s.time.sleep.side_effect = self.tick

    def tick(self, elapsed):
        self.now += elapsed
        if self.now > 60:
            self.fail("unbounded retry")
        if self.initial["kind"] == "agent":
            self.initial.update(kind="run", pid=43, since=11, inherited=self.lease, until=17,
                                launches=self.s.json.loads(self.record.read_text())["proof"])
            self.s.save(self.holder, self.initial)

    def watch(self):
        return self.s.exclusive("android", self.record, "watch", (self.expected, self.token))

    def test_another_session_cannot_start_a_watch_from_public_records(self):
        self.tick(1)
        self.s.manual_session.return_value = "other"
        self.now = 30
        def dispatch(token):
            with patch.object(sys, "stdin", io.TextIOWrapper(io.BytesIO(token))):
                return self.s.main("exclusive", "android", str(self.record), "watch", self.expected)
        for token in (b"", self.initial["watch_key"].encode(), b"b"*64):
            self.assertEqual(dispatch(token), 3)
            self.s.shutdown.assert_not_called()
            self.assertTrue(self.record.exists())
        self.s.manual_session.return_value = "one"
        self.assertEqual(dispatch(self.token), 0)
        self.s.shutdown.assert_called_once()

    def test_watch_waits_for_last_worker_after_runner_exit(self):
        self.tick(1)
        s = self.s
        s.save(self.holder.with_name("group"), dict(group=123, group_started="before"))
        def alive(pid, signal):
            self.assertEqual((pid, signal), (-123, 0))
            if self.now >= 25:
                raise ProcessLookupError
        s.shutdown.side_effect = lambda *args: self.assertGreaterEqual(self.now, 25)
        with patch.object(s.os, "kill", side_effect=alive), patch.object(
                s.sp, "run", return_value=Mock(returncode=0, stdout="123 123 S before", stderr="")):
            self.assertEqual(self.watch(), 0)
        s.shutdown.assert_called_once()

    def test_termination_request_does_not_transfer_a_busy_slot(self):
        source = (LIB / "common.sh").read_text()
        def function(name):
            start = source.index(name + "() {")
            return source[start:source.index("\n}", start)+2]
        script = "\n".join(function(name) for name in (
            "held_group_done", "stop_held_group", "hold_group", "hold_release"))
        script += """
HOLD_PLACE="$PWD"
record=android.lock/group
echo '{"group":123,"group_started":"first"}' >"$record"
process_started() { echo first; }
hold_is_mine() { return 0; }
holder_is_mine() { return 0; }
hold_holder() { echo '{}'; }
python3() { [ "$3" = group-done ] && [ -f finished ]; }
kill() { [ "$*" = "-TERM -- -123" ] || exit 10; touch requested; }
if stop_held_group "$record"; then exit 1; fi
[ -f requested ] || exit 2
if hold_group android 456 || hold_release android; then exit 3; fi
[ "$(jq .group "$record")" = 123 ] || exit 4
touch finished
stop_held_group "$record" && hold_group android 456 &&
  [ "$(jq .group "$record")" = 456 ] && hold_release android
"""
        subprocess.run(["bash", "-c", script], cwd=self.s.home, check=True)

    def test_missing_holder_does_not_remove_a_working_group(self):
        script = reservation_functions() + """
mkdir ios.lock
touch ios.lock/group
hold_holder() { return 1; }
hold_ran_out() { return 0; }
held_group_done() { test -f finished; }
stop_held_group() { exit 10; }
hold_take_over ios ios.lock "" && exit 1
test -f ios.lock/group && test ! -d ios.lock.taking || exit 2
touch finished
hold_take_over ios ios.lock "" && test ! -d ios.lock
"""
        subprocess.run(["bash", "-c", script], cwd=self.s.home, check=True)

    def test_registration_rejects_relocked_attempt_after_original_worker_exits(self):
        s = self.s
        record = s.home / "ios.run.test.group"
        s.save(record, dict(group=42, attempt=True))
        s.save(s.registry, {"target": dict(run="ios.run.test", owner=s.root,
                                           checkout=["same"], descriptor="original")})
        with record.open() as reopened, patch.dict(s.os.environ, E2E_ATTEMPT=record.name):
            lock = s.fcntl.flock
            lock(reopened, s.fcntl.LOCK_EX)
            with patch.object(s.os, "fstat", return_value=record.stat()), patch.object(
                    s.fcntl, "flock", side_effect=lambda f, flags: lock(reopened if f == 9 else f, flags)
            ), patch.object(s, "descriptor_identity", return_value=None), patch.object(
                    s.sp, "check_output", return_value="start"):
                self.assertEqual(s.register_worker(), 75)
            self.assertFalse(list(s.home.glob("*.worker.*")))

    def test_worker_registers_itself_only_from_original_checkout_with_inherited_lock(self):
        s = self.s
        project = s.home / "project"
        project.mkdir()
        env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
        subprocess.run(["git", "init", "-q"], cwd=project, env=env, check=True)
        record = s.home / "ios.run.test.group"
        s.save(record, dict(group=42, attempt=True))
        env.update(E2E_ATTEMPT=record.name, DEVICE_LOCK_DIR=str(s.home),
                   E2E_REGISTER_WORKER=str(LIB / "device.sh"), PROJECT=str(project))
        directory = project / ".git"
        info = directory.stat()
        s.save(s.registry, {"target": dict(run="ios.run.test", owner=str(project),
                                           checkout=[str(directory), info.st_dev, info.st_ino],
                                           descriptor=s.hashlib.sha256(b"42").hexdigest())})
        # The worker owns fd 9. A helper can set the lock on that open description.
        script = r"""
set -eu
exec 9<>"$E2E_ATTEMPT"
python3 -c 'import fcntl, os; fcntl.flock(9, fcntl.LOCK_EX); os.lseek(9, 42, 0)'
refused() {
    if "$E2E_REGISTER_WORKER" register-worker; then exit 2; else test "$?" = "$1"; fi
    test ! -e "$DEVICE_LOCK_DIR/$E2E_ATTEMPT.worker.$$"
}
refused 1
git init -q other
cd other
refused 75
cd "$PROJECT"
refused 1 9>&-
"$E2E_REGISTER_WORKER" register-worker
echo "$$"
"""
        worker = subprocess.run(["bash", "-c", script], cwd=s.home, env=env,
                                text=True, capture_output=True, timeout=30)
        self.assertEqual(worker.returncode, 0, worker.stderr)
        pid = int(worker.stdout.strip())
        entry, = s.home.glob("*.worker.*")
        self.assertEqual(entry.name, f"{record.name}.worker.{pid}")
        self.assertEqual(s.json.loads(entry.read_text())["pid"], pid)

    def test_detached_worker_needs_inherited_lock_and_original_pid(self):
        s = self.s
        record = s.home / "ios.run.test.group"
        s.save(record, dict(group=42, attempt=True))
        s.save(s.registry, {"target": dict(run="ios.run.test", owner=s.root,
                                           checkout=["same"], descriptor="original")})
        s.descriptor_identity = Mock(return_value="original")
        with patch.dict(s.os.environ, E2E_ATTEMPT=record.name), patch.object(
                s.os, "getppid", return_value=66), record.open() as inherited:
            with patch.object(s.os, "fstat", return_value=record.stat()):
                self.assertEqual(s.register_worker(), 75)
            s.fcntl.flock(inherited, s.fcntl.LOCK_EX)
            with record.open() as reopened, patch.object(s.os, "fstat", return_value=record.stat()):
                original = s.fcntl.flock

                def use_descriptor(handle, flags):
                    return original(descriptor if handle == 9 else handle, flags)

                with patch.object(s.fcntl, "flock", side_effect=use_descriptor):
                    descriptor = reopened
                    with self.assertRaises(BlockingIOError):
                        s.register_worker()
                    descriptor = inherited
                    with patch.object(s.sp, "check_output", return_value="start"):
                        self.assertEqual(s.register_worker(), 0)
        worker = record.with_name(record.name + ".worker.66")
        self.assertTrue(worker.exists())
        s.runner_gone = self.runner_gone

        def probe(pid, sig):
            if pid != 66:
                raise ProcessLookupError

        with patch.object(s.os, "kill", side_effect=probe), patch.object(s.sp, "run") as ps:
            ps.return_value = Mock(returncode=0, stdout="start")
            self.assertFalse(s.group_done(record))
            ps.return_value.stdout = "new process"
            self.assertTrue(s.group_done(record))
            self.assertFalse(worker.exists())

    def test_targeted_harness_inherits_attempt_lock_on_the_run_descriptor(self):
        source = (LIB / "e2e-gate.sh").read_text()
        start = source.index("call_harness() {")
        fragment = source[start:source.index("\n}", start)+2]
        (self.s.home / "simulators.py").write_text("""import os, sys
assert sys.argv[1:] == [os.getcwd(), "verify-run", "test", "ios.run.test"]
assert os.path.samestat(os.fstat(9), os.stat("ios.run.test"))
open("verified", "w").close()
""")
        harness = self.s.home / "check"
        harness.write_text("""#!/usr/bin/env python3
import fcntl, os
assert os.path.samestat(os.fstat(9), os.stat("ios.run.test.group"))
assert os.lseek(9, 0, os.SEEK_CUR) == 323
with open("ios.run.test.group") as probe:
    try:
        fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        assert os.path.exists("verified")
        open("attempted", "w").close()
        raise SystemExit(75)
raise SystemExit(1)
""")
        harness.chmod(0o700)
        script = fragment + """
set -u
HELD="" IOS_RUN=ios.run.test IOS_UDID=test E2E_CHOSEN=false E2E_TIMEOUT=0
RUN_DIR=$PWD HARNESS=$PWD/check LIB_DIR=$PWD HOLD_PLACE=$PWD
mkdir e2e
touch "$IOS_RUN"
exec 9<"$IOS_RUN"
python3 -c 'import os; os.lseek(9, 323, os.SEEK_SET)'
call_harness ios e2e || exit 1
test "$exit_code" = 75 && test -f attempted || exit 2
python3 -c 'import os; assert os.path.samestat(os.fstat(9), os.stat("ios.run.test"))'
"""
        result = subprocess.run(["bash", "-c", script], cwd=self.s.home,
                                check=True, timeout=15, stderr=subprocess.PIPE, text=True)
        self.assertEqual(result.stderr, "")

    def test_targeted_retry_waits_for_worker_outside_the_original_group(self):
        s = self.s
        record = s.home / "ios.go"
        s.save(record, dict(group=42, attempt=True))
        with patch.object(s.os, "kill", side_effect=ProcessLookupError):
            with record.open() as handle:
                s.fcntl.flock(handle, s.fcntl.LOCK_EX)
                self.assertFalse(s.group_done(record))
            self.assertTrue(s.group_done(record))

    def test_retry_uses_the_existing_pause_for_draining_workers(self):
        source = (LIB / "e2e-gate.sh").read_text()
        start = source.index('      group_record=""')
        loop = source[start:source.index("      record_release", start)]
        script = """
set -u
platform=android HELD=android HOLD_PLACE=$PWD directory=$PWD/results IOS_RUN="" RUN_DIR=$PWD
REPEAT_PAUSE=4 E2E_WAIT=10 HOLD_WAITED=2 E2E_TIMEOUT=20 WAITED=0
held_group_done() { [ "$slept" -ge "$drains" ]; }
hold_is_mine() { [ "$drains" != 7 ]; }
add_platform() { echo busy; }
call_harness() { attempts=$((attempts+1)); exit_code=75; }
sleep() { slept=$((slept+$1)); SECONDS=$((SECONDS+$1)); }
for drains in 4 6 7 25; do
  attempts=0 slept=0 absent="" BUSY=""
""" + loop + """
  if [ "$drains" -eq 7 ]; then
    [ "$attempts" = 1 ] && [ "$BUSY" = busy ] && [ "$try" = second ] || exit 4
  elif [ "$drains" -lt 10 ]; then
    [ "$attempts" = 2 ] && [ "$slept" = "$drains" ] || exit 2
  else
    [ "$try" = second ] && [ "$BUSY" = busy ] && [ "$slept" = 8 ] || exit 3
    [ "$attempts" = 1 ] && [ -n "$absent" ] || exit 5
  fi
done
# Once a busy group was observed, a late wake cannot authorize the retry.
attempts=0 slept=0 absent="" BUSY="" drains=9
sleep() {
  local elapsed=$1
  if [ "$slept" -gt 0 ]; then elapsed=$((elapsed+4)); fi
  slept=$((slept+elapsed))
  SECONDS=$((SECONDS+elapsed))
}
""" + loop + """
[ "$attempts" = 1 ] && [ "$BUSY" = busy ] && [ "$slept" = 9 ] || exit 7
# An immediately free device requires no additional wait budget.
E2E_WAIT=0 HOLD_WAITED=0 E2E_TIMEOUT=2 drains=0
attempts=0 slept=0 absent="" BUSY=""
""" + loop + """
[ "$attempts" = 2 ] && [ "$slept" = 4 ] || exit 8
unset HOLD_WAITED
HELD="" attempts=0 slept=0 absent=""
""" + loop + """
[ "$attempts" = 2 ] && [ "$slept" = 4 ] || exit 6
platform=ios IOS_RUN=ios.run.target HOLD_WAITED=0 E2E_WAIT=2 drains=25
hold_is_mine() { exit 19; }
attempts=0 slept=0 absent="" BUSY=""
""" + loop + """
[ "$attempts" = 1 ] && [ "$BUSY" = busy ] || exit 9
drains=0 attempts=0 slept=0 absent="" BUSY=""
""" + loop + """
[ "$attempts" = 2 ] && [ -z "$BUSY" ] || exit 10
"""
        subprocess.run(["bash", "-c", script], cwd=self.s.home, check=True)

    def test_linux_group_is_not_a_session(self):
        s = self.s
        record = self.holder.with_name("group")
        s.save(record, dict(group=123, group_started="before"))
        with patch.object(s.sys, "platform", "linux"), patch.object(s.os, "kill"), \
                patch.object(s.sp, "run") as read:
            members = Mock(returncode=0, stdout="123\n", stderr="")
            zombie = Mock(returncode=0, stdout="123 123 Z before", stderr="")
            read.side_effect = [members, zombie, members]
            self.assertTrue(s.group_done(record))
            self.assertEqual(read.call_args_list[0].args[0], ["pgrep", "-g", "123"])
            self.assertEqual(read.call_args_list[1].args[0][:3], ["ps", "-p", "123"])
            more = Mock(returncode=0, stdout="123\n124\n", stderr="")
            read.side_effect = [members, zombie, more]
            self.assertFalse(s.group_done(record))
            read.side_effect = [more, Mock(returncode=0, stderr="",
                                          stdout="123 123 Z before\n123 124 R after")]
            self.assertFalse(s.group_done(record))
            for bad in (FileNotFoundError(), Mock(returncode=1, stdout="", stderr=""),
                        Mock(returncode=0, stdout="--help", stderr="")):
                read.side_effect = [bad]
                self.assertFalse(s.group_done(record))

    def test_absent_leader_cannot_authorize_stopping_a_reused_group(self):
        source = (LIB / "common.sh").read_text()
        start = source.index("stop_held_group() {")
        script = source[start:source.index("\n}", start)+2] + """
echo '{"group":123,"group_started":"first"}' >group
held_group_done() { test -f finished; }
process_started() { echo "$observed"; }
process_gone() { return 0; }
kill() { exit 10; }
observed=second
stop_held_group group || exit 1
observed=""
stop_held_group group && exit 2
touch finished
stop_held_group group
"""
        subprocess.run(["bash", "-c", script], cwd=self.s.home, check=True)

    def test_replacement_leader_is_not_a_remaining_worker(self):
        platform = patch.object(self.s.sys, "platform", "darwin")
        platform.start()
        self.addCleanup(platform.stop)
        s = self.s
        record = self.holder.with_name("group")
        s.save(record, dict(group=123, group_started="before"))
        with patch.object(s.os, "kill"), patch.object(s.sp, "run") as read:
            read.return_value = Mock(returncode=0, stdout="123 123 S after", stderr="")
            self.assertTrue(s.group_done(record))
            read.return_value.stdout = "123 124 S after"
            self.assertFalse(s.group_done(record))
            read.return_value.stdout = "123 123 S before"
            self.assertFalse(s.group_done(record))

    def test_group_disposition(self):
        platform = patch.object(self.s.sys, "platform", "darwin")
        platform.start()
        self.addCleanup(platform.stop)
        s = self.s
        record = self.holder.with_name("group")
        self.assertTrue(s.group_done(record))
        with patch.object(s.os, "kill") as probe, patch.object(s.sp, "run") as read:
            for value in (None, {}, {"group": True}, {"group": 0}, {"group": -4}):
                s.save(record, value)
                self.assertFalse(s.group_done(record))
            probe.assert_not_called()
            s.save(record, dict(group=123, group_started="before"))
            for rows, done in (("123 123 Z before", True), ("123 123 Z before\n123 124 S after", False), ("", False),
                               ("124 124 Z before", False), ("123", False)):
                read.return_value = Mock(returncode=0, stdout=rows, stderr="")
                self.assertEqual(s.group_done(record), done)
            probe.side_effect = PermissionError
            self.assertFalse(s.group_done(record))
            probe.side_effect = ProcessLookupError
            self.assertTrue(s.group_done(record))

    def test_replaced_before_first_read(self):
        for changes in (dict(session="replacement"), dict(pid_started="replacement")):
            with self.subTest(changes=changes):
                replacement = {**self.initial, **changes, "until": 10}
                self.s.save(self.holder, replacement)
                data = self.s.json.loads(self.record.read_text())
                data["lease"] = {k: replacement[k] for k in self.lease}
                self.s.save(self.record, data)
                self.assertEqual(self.watch(), 3)
                self.s.shutdown.assert_not_called()

    def test_expired_clock_does_not_stop_a_live_runner(self):
        self.tick(1)
        s = self.s
        s.runner_gone = self.runner_gone
        s.shutdown.side_effect = lambda *args: self.assertGreaterEqual(self.now, 25)
        def epoch(*args, **kwargs):
            return Mock(stdout="then" if self.now < 25 else "reused", returncode=0)
        with patch.object(s.os, "kill"), patch.object(s.sp, "run", side_effect=epoch):
            self.assertEqual(self.watch(), 0)
        s.shutdown.assert_called_once()

    def test_runner_appears_while_watcher_enters_lock(self):
        self.now = 13
        s = self.s
        s.runner_gone.side_effect = lambda held: self.now >= 25
        s.shutdown.side_effect = lambda *args: self.assertGreaterEqual(self.now, 25)
        mkdir = Path.mkdir
        def enter(path, *args, **kwargs):
            if path.name == "android.lock.taking" and self.initial["kind"] == "agent":
                self.tick(5)
            return mkdir(path, *args, **kwargs)
        with patch.object(Path, "mkdir", enter):
            self.assertEqual(self.watch(), 0)
        s.shutdown.assert_called_once()

    def test_unknown_runner_identity_is_not_expiry(self):
        held = dict(pid=43, pid_started="then")
        with patch.object(self.s.os, "kill") as probe, patch.object(self.s.sp, "run") as read:
            read.return_value = Mock(returncode=1, stdout="other")
            self.assertFalse(self.runner_gone(held))
            read.return_value = Mock(returncode=0, stdout=" ")
            self.assertFalse(self.runner_gone(held))
            read.side_effect = subprocess.TimeoutExpired("ps", 5)
            self.assertFalse(self.runner_gone(held))
            probe.side_effect = PermissionError()
            self.assertFalse(self.runner_gone(held))
            probe.side_effect = ProcessLookupError()
            self.assertTrue(self.runner_gone(held))

    def test_first_read_after_transfer(self):
        self.tick(1)
        self.assertEqual(self.watch(), 0)
        self.s.shutdown.assert_called_once()

    def read_fault(self, fail_on, replace):
        reads = 0
        read = Path.read_text
        def flaky(path, *args, **kwargs):
            nonlocal reads
            if path == self.holder:
                reads += 1
                if reads == fail_on:
                    if replace:
                        self.initial["session"] = "replacement"
                        self.s.save(self.holder, self.initial)
                    raise OSError("transient read")
            return read(path, *args, **kwargs)
        with patch.object(Path, "read_text", flaky):
            self.assertEqual(self.watch(), 3 if replace else 0)
        self.assertEqual(self.s.shutdown.call_count, 0 if replace else 1)

    def test_first_holder_read_fails(self):
        self.read_fault(1, False)

    def test_later_holder_read_fails(self):
        self.read_fault(2, False)

    def test_replaced_during_read_failure(self):
        self.read_fault(2, True)

    def test_inherit_and_retry(self):
        def stop(*args):
            self.assertGreaterEqual(self.now, 17)
            if self.s.shutdown.call_count == 1:
                raise subprocess.TimeoutExpired("double", 1)
        self.s.shutdown.side_effect = stop
        self.assertEqual(self.watch(), 0)
        self.assertEqual(self.s.shutdown.call_count, 2)
        self.assertFalse(self.record.exists())

    def test_checkout_unreadable_then_verified(self):
        self.s.checkout_identity.side_effect = [
            subprocess.CalledProcessError(1, "git"), OSError("busy"), ["same"], ["same"], ["same"]]
        self.assertEqual(self.watch(), 0)
        self.assertEqual(self.s.checkout_identity.call_count, 5)
        self.s.shutdown.assert_called_once()

    def test_checkout_changed_while_unreadable(self):
        self.s.checkout_identity.side_effect = [OSError("busy"), ["replacement"]]
        self.assertEqual(self.watch(), 3)
        self.assertEqual(self.s.checkout_identity.call_count, 2)
        self.s.shutdown.assert_not_called()

    def test_waiter_cannot_take_slot_between_timeout_and_retry(self):
        def stop(*args):
            if self.s.shutdown.call_count <= 2:
                self.now += 16
                raise subprocess.TimeoutExpired("double", 15)
        def waiter(seconds):
            self.tick(seconds)
            if self.now > 20 and not (self.s.home / "android.lock.taking").exists():
                self.s.save(self.holder, dict(self.initial, session="other"))
        self.s.shutdown.side_effect = stop
        self.s.time.sleep.side_effect = waiter
        self.assertEqual(self.watch(), 0)
        self.assertEqual(self.s.shutdown.call_count, 3)

    def test_persistent_failures_yield_the_slot_after_takeover_grace(self):
        taking = self.s.home / "android.lock.taking"
        sleeps = []
        def waiter(seconds):
            if taking.exists():
                sleeps.append(seconds)
            elif self.s.shutdown.called:
                self.s.save(self.holder, dict(self.initial, session="other"))
            self.tick(seconds)
        self.s.shutdown.side_effect = OSError("persistent")
        self.s.time.sleep.side_effect = waiter
        self.assertEqual(self.watch(), 3)
        self.assertLessEqual(sum(sleeps), 3)
        self.assertTrue(self.record.exists())
        self.assertFalse(taking.exists())

    def test_slow_cleanup_survives_takeover_in_another_process(self):
        import os
        taking = self.s.home / "android.lock.taking"
        def waiter():
            if taking.exists():
                os.utime(taking, (1, 1))
                subprocess.run([sys.executable, str(LIB / "simulators.py"), str(self.s.home),
                                "retire", "android"], check=True)
            if not taking.exists():
                self.s.save(self.holder, dict(self.initial, session="other"))
        def stop(*args):
            if self.s.shutdown.call_count < 3:
                self.now += 30
                waiter()
                raise subprocess.TimeoutExpired("double", 30)
        def advance(seconds):
            if self.now < 20:
                self.tick(seconds)
            else:
                self.now += seconds
                self.assertLess(self.now, 120)
                waiter()
        self.s.shutdown.side_effect = stop
        self.s.time.sleep.side_effect = advance
        self.assertEqual(self.watch(), 0)
        self.assertEqual(self.s.shutdown.call_count, 3)
        self.assertFalse(taking.exists())

    def test_retire_abandoned_cleanup_only_after_grace(self):
        import os
        taking = self.s.home / "android.lock.taking"
        taking.mkdir()
        self.assertEqual(list(taking.iterdir()), [])
        self.s.retire("android")
        self.assertTrue(taking.exists())
        self.now = 120
        os.utime(taking, (1, 1))
        self.s.retire("android")
        self.assertFalse(taking.exists())
        self.assertTrue(self.holder.exists())

    def test_checkout_replaced_during_inventory(self):
        s = self.s
        s.shutdown = self.shutdown
        s.sp = fake_driver()
        def probe(key):
            s.checkout_identity.return_value = ["other"]
            return "old"
        s.android_launch = probe
        self.assertEqual(self.watch(), 3)
        s.sp.run.assert_not_called()
        self.assertTrue(self.record.exists())

    def test_holder_replaced_during_inventory(self):
        s = self.s
        s.shutdown = self.shutdown
        s.sp = fake_driver()
        def probe(key):
            s.save(self.holder, dict(self.initial, session="other"))
            return "old"
        s.android_launch = probe
        self.assertEqual(self.watch(), 3)
        s.sp.run.assert_not_called()
        self.assertTrue(self.record.exists())

    def test_slow_timeout(self):
        def stop(*args):
            if self.s.shutdown.call_count == 1:
                self.now += 16
                raise subprocess.TimeoutExpired("double", 15)
        self.s.shutdown.side_effect = stop
        self.assertEqual(self.watch(), 0)
        self.assertEqual(self.s.shutdown.call_count, 2)

    def test_second_runner_cannot_inherit_the_watch(self):
        def transfer(delay):
            self.tick(delay)
            if self.now >= 15:
                self.initial["pid_started"] = "replacement"
                self.s.save(self.holder, self.initial)
        self.s.time.sleep.side_effect = transfer
        self.assertEqual(self.watch(), 3)
        self.s.shutdown.assert_not_called()

    def test_no_transfer_to_foreign_session(self):
        self.initial["session"] = "other"
        self.assertEqual(self.watch(), 3)
        self.s.shutdown.assert_not_called()

    def test_no_transfer_to_new_checkout(self):
        self.s.checkout_identity.return_value = ["other"]
        self.assertEqual(self.watch(), 3)
        self.s.shutdown.assert_not_called()

    def test_busy_then_renewed(self):
        taking = self.s.home / "android.lock.taking"
        taking.mkdir()
        def wake(elapsed):
            self.tick(elapsed)
            if self.now > 17 and taking.is_dir():
                self.initial["until"] = 24
                self.s.save(self.holder, self.initial)
                taking.rmdir()
        self.s.time.sleep.side_effect = wake
        self.assertEqual(self.watch(), 0)
        self.assertGreaterEqual(self.now, 24)
        self.s.shutdown.assert_called_once()

    def test_exit_after_failed_transfer(self):
        source = (LIB / "e2e-gate.sh").read_text()
        start = source.index("release_platform() {")
        end = source.index("trap finish_releases EXIT", start)
        script = source[start:end] + """
HELD="" IOS_RUN="" RUN_TICKET="" RENEWER="" PENDING_RELEASES=android
hold_release() { return 1; }
say_next_step() { echo "$1"; }
trap finish_releases EXIT
exit "$1"
"""
        for status, expected in ((0, 75), (143, 143)):
            result = subprocess.run(["bash", "-c", script, "test", str(status)], cwd=self.s.home,
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, expected)
            self.assertEqual(result.stdout.strip(), str(expected))

    def test_dispatch_rechecks_boot_and_reservation_after_discovery(self):
        s = self.s
        key, run = "test", "ios.run.test"
        s.gate.mkdir()
        s.save(s.gate / "holder", dict(kind="simulators", token="test", until=20))
        device = ("runtime", dict(udid=key, name="test", state="Booted", lastBootedAt="2025-03-01T10:00:00Z"))
        s.boot_tag = Mock(return_value="original")
        s.inventory = Mock(return_value={key: device})
        s.owns_run = Mock(return_value=True)
        s.descriptor_identity = Mock(return_value=123)
        entry = dict(run=run, owner=s.root, descriptor=123, checkout=["same"],
                     gate_token="test", until=20, boot=s.ios_identity(device))
        s.save(s.registry, {key: entry})
        self.assertEqual(s.main("verify-run", key, run), 0)
        s.boot_tag.return_value = "replacement"
        with self.assertRaises(s.LeaseEnded):
            s.main("verify-run", key, run)
        def transfer():
            s.save(s.registry, {key: dict(entry, descriptor=456)})
            return {key: device}
        s.boot_tag.return_value = "original"
        s.inventory.side_effect = transfer
        with self.assertRaises(s.LeaseEnded):
            s.main("verify-run", key, run)

    def test_targeted_retry_respects_original_deadline(self):
        self.targeted_retry(True)

    def test_manual_retry_respects_original_deadline(self):
        self.targeted_retry(False)

    def test_retry_rejects_replaced_checkout(self):
        self.targeted_retry(True, replace=True)

    def test_explicit_cleanup_and_watcher_wait_for_group_without_descriptors(self):
        self.targeted_retry(True, watcher="worker")

    def test_watcher_finishes_before_gate(self):
        self.targeted_retry(True, watcher="success")

    def test_watcher_cannot_confirm_replaced_launch(self):
        self.targeted_retry(True, watcher="changed")

    def test_watcher_retries_a_failed_boot_tag_command(self):
        self.targeted_retry(True, watcher="retry")

    def test_watcher_rechecks_boot_after_failed_tag_command(self):
        self.targeted_retry(True, watcher="restarted")

    def test_restarted_without_a_readable_tag_frees_the_old_reservation(self):
        self.targeted_retry(True, watcher="untagged")

    def test_invalid_timestamp_cannot_retire_a_reservation(self):
        self.targeted_retry(True, watcher="invalid")

    def test_uncertain_timestamp_preserves_retry_without_a_readable_tag(self):
        self.targeted_retry(True, watcher="uncertain")

    def targeted_retry(self, automated, replace=False, watcher=None):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        s.gate.mkdir()
        s.save(s.gate / "holder", dict(kind="simulators", token="test", until=20))
        s.boot_tag = lambda device: "fixture" if device == key else None
        device = ("runtime", dict(udid=key, name="test", state="Booted", lastBootedAt="2025-03-01T10:00:00Z",
                                  deviceTypeIdentifier="model"))
        s.inventory = Mock(return_value={key: device})
        s.owns_run = Mock(return_value=True)
        s.descriptor_identity = Mock(return_value=123)
        s.sp = fake_driver()
        s.sp.check_output.side_effect = [subprocess.TimeoutExpired("double", 1), ""]
        entry = dict(run="ios.run.test", owner=s.root, descriptor=123, checkout=["same"],
                     gate_token="test", name="test", model="model", runtime="runtime",
                     since=10, until=20, boot=s.ios_identity(device))
        if not automated:
            entry.pop("run")
            entry.pop("descriptor")
            entry["session"] = "one"
        s.save(s.registry, {key: entry})
        with patch.dict(s.os.environ):
            if automated:
                s.os.environ["REVIEW_RUN_LEASE"] = entry["run"]
            else:
                s.os.environ.pop("REVIEW_RUN_LEASE", None)
            action = "release"
            if automated:
                self.assertEqual(s.step("finish-run", []), 143)
                self.assertEqual(s.step("release", []), 76)
                action = "finish-run"
                if watcher:
                    s.sp.check_output.side_effect = [""]
                    if watcher == "worker":
                        record = s.home / (entry["run"] + ".group")
                        s.save(record, dict(group=42, attempt=True))
                        with patch.object(s, "in_use", return_value=False), patch.object(
                                s, "group_done", return_value=False) as done:
                            self.assertEqual(s.step(action, []), 75)
                            self.assertEqual(s.step("watch", []), 0)
                            done.assert_called_with(record)
                            s.sp.check_output.assert_not_called()
                        with patch.object(s.os, "kill", side_effect=ProcessLookupError):
                            self.assertEqual(s.step("watch", []), 3)
                        self.assertFalse(record.exists())
                        self.assertEqual(s.step(action, []), 0)
                        self.assertEqual(s.sp.check_output.call_count, 1)
                        return
                    if watcher in ("retry", "restarted", "invalid", "uncertain"):
                        if watcher == "invalid":
                            device[1]["lastBootedAt"] = 1
                        if watcher == "uncertain":
                            device[1]["lastBootedAt"] = "2025-03-01T11:00:00.000+01:00"
                        s.sp.CalledProcessError = subprocess.CalledProcessError
                        tag = "new owner" if watcher == "restarted" else "fixture"
                        s.boot_tag = (Mock(return_value=tag) if watcher == "invalid" else
                                      Mock(side_effect=[subprocess.CalledProcessError(1, "getenv"), tag]))
                        self.assertEqual(s.step("watch", []), 0)
                        pending = s.json.loads(s.registry.read_text())[key]
                        self.assertEqual(pending["boot"], entry["boot"])
                        self.assertEqual(s.step("watch", []), 0)
                        if watcher == "invalid":
                            s.boot_tag.assert_not_called()
                        else:
                            s.boot_tag.assert_called_once_with(key)
                        s.sp.check_output.assert_not_called()
                        self.now = pending["retry"] + 1
                        if watcher == "invalid":
                            device[1]["lastBootedAt"] = entry["boot"][-1]
                        watcher = "restarted" if watcher == "restarted" else "success"
                    if watcher == "untagged":
                        device[1]["lastBootedAt"] = "2025-03-01T09:00:01-01:00"
                        s.boot_tag = Mock(side_effect=subprocess.CalledProcessError(1, "getenv"))
                        result = s.step("watch", [])
                        retired = s.json.loads(s.registry.read_text())[key]
                        self.assertNotIn("owner", retired)
                        self.assertEqual(retired["unresolved"]["boot"], entry["boot"])
                        self.assertEqual(result, 3)
                        s.sp.check_output.assert_not_called()
                        return
                    if watcher == "changed":
                        device[1]["lastBootedAt"] = "2025-03-01T09:00:01-01:00"
                    self.assertEqual(s.step("watch", []), 3)
                    self.assertEqual(s.step(action, []), 0 if watcher == "success" else 3)
                    self.assertEqual(s.sp.check_output.call_count, int(watcher == "success"))
                    with patch.object(s.os, "getppid", return_value=-1):
                        self.assertNotEqual(s.step(action, []), 0)
                    s.checkout_identity.return_value = ["other"]
                    self.assertNotEqual(s.step(action, []), 0)
                    return
                with patch.object(s, "in_use", return_value=True):
                    self.assertEqual(s.step(action, []), 75)
                with patch.object(s.os, "getppid", return_value=-1):
                    self.assertEqual(s.step(action, []), 143)
                s.sp.check_output.assert_not_called()
            self.assertEqual(s.step(action, []), 1)
            self.assertEqual(s.json.loads(s.registry.read_text())[key]["until"], 20)
            if replace:
                s.checkout_identity.return_value = ["other"]
                self.assertEqual(s.step(action, []), 143)
                self.assertEqual(s.json.loads(s.registry.read_text())[key]["owner"], s.root)
                self.assertEqual(s.sp.check_output.call_count, 1)
                return
            if not automated:
                self.now = 15
                self.assertEqual(s.step("watch", []), 0)
                self.assertEqual(s.sp.check_output.call_count, 1)
            self.assertEqual(s.step(action, []), 0)
        self.assertEqual(s.sp.check_output.call_count, 2)

    def test_no_reservation_is_success_only_without_an_acquired_target(self):
        source = (LIB / "e2e-gate.sh").read_text()
        start = source.index("release_platform() {")
        fragment = source[start:source.index("\n}", start)+2]
        script = fragment + """
HELD="" IOS_RUN="ios.run.test" IOS_UDID="$1" RUN_TICKET="" RENEWER="" calls=0
touch "$IOS_RUN"
exec 9<"$IOS_RUN"
python3() {
    calls=$((calls+1))
    if [ "$calls" -eq 1 ]; then return 1; fi
    return 3
}
release_platform
"""
        for uid, expected in (("reserved", 1), ("", 0)):
            result = subprocess.run(["bash", "-c", script, "test", uid], cwd=self.s.home)
            self.assertEqual(result.returncode, expected)

    def test_targeted_retry_keeps_descriptor(self):
        source = (LIB / "e2e-gate.sh").read_text()
        start = source.index("release_platform() {")
        fragment = source[start:source.index("\n}", start)+2]
        script = fragment + """
HELD="" IOS_RUN="ios.run.test" RUN_TICKET="" RENEWER="" calls=0
touch "$IOS_RUN"
exec 9<"$IOS_RUN"
python3() {
    calls=$((calls+1))
    test -e /dev/fd/9 || return 143
    [ "$calls" -ge 2 ]
}
release_platform || release_platform || exit 1
[ "$calls" = 2 ] && [ -z "$IOS_RUN" ] && [ ! -e /dev/fd/9 ]
"""
        subprocess.run(["bash", "-c", script], cwd=self.s.home, check=True)

    def test_release_checks_snapshot_and_preserves_a_replacement(self):
        script = reservation_functions()
        script += """
HOLD_PROCESS_START=known HOLD_PLACE="$PWD" LIB_DIR=unused
mkdir ios.lock
echo "{\\"pid\\":$$,\\"pid_started\\":\\"known\\",\\"inherited\\":{}}" >ios.lock/holder
jq() {
    case "$*" in *inherited*) return 2 ;; esac
    command jq "$@"
}
python3() {
    if [ "$1" = unused/simulators.py ]; then release_driver "$@"; else command python3 "$@"; fi
}
release_driver() { return 1; }
if hold_release ios || [ ! -f ios.lock/holder ]; then exit 1; fi
unset -f jq
release_driver() { echo '{"pid":-1}' >ios.lock/holder; }
if hold_release ios || [ ! -f ios.lock/holder ]; then exit 2; fi
jq -e '.pid == -1' ios.lock/holder || exit 3
jq -n --argjson pid "$$" '{pid:$pid,pid_started:"known"}' >ios.lock/holder
release_driver() { exit 4; }
hold_release ios && [ ! -e ios.lock ] && [ ! -e ios.lock.taking ]
"""
        subprocess.run(["bash", "-c", script], cwd=self.s.home, check=True)

    def test_changed_session_cannot_finish_another_release(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        self.s.shutdown.side_effect = [OSError("unreachable"), None]
        with self.assertRaises(ValueError):
            self.s.exclusive("android", self.record, "finish")
        self.s.manual_session.return_value = "other"
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 3)
        self.s.manual_session.return_value = "one"
        self.s.save(self.holder, dict(self.initial, session="other"))
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 3)
        self.s.shutdown.assert_called_once()

    def test_failed_release_cannot_accept_a_new_boot_in_a_fresh_finish(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        self.s.shutdown.side_effect = [OSError("unreachable"), None]
        with self.assertRaises(ValueError):
            self.s.exclusive("android", self.record, "finish")
        data = self.s.json.loads(self.record.read_text())
        data["proof"]["emulator-5554"] = "replacement"
        self.s.save(self.record, data)
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 3)
        self.s.shutdown.assert_called_once()
        self.assertEqual(self.s.json.loads(self.record.read_text()), data)

    def test_real_transfer_preserves_shutdown_deadline(self):
        for remaining in (10, 1800):
            script = r"""
set -e
HOLD_PLACE=$PWD
HOLD_PROCESS_START=current
hold_holder() { cat "$1/holder"; }
hold_is_this_copys_check() { return 0; }
json_holds() { jq -e "$1" >/dev/null; }
record="android.booted.$(printf '%s' "$(pwd)" | cksum | cut -d ' ' -f 1)"
jq -n --argjson left "$1" '{pid:42,pid_started:"then",since:1,session:"one",kind:"agent",until:(now+$left),
    root:"fixture",checkout:["fixture/.git",1,2],watched:{device:"boot"}}' >android.lock/holder
jq '.until' android.lock/holder >expected
jq '{root,checkout,lease:{pid,pid_started,since,session},devices:["device"],proof:.watched}' android.lock/holder >"$record"
hold_take android tests run 120 0
jq -e --slurpfile deadline expected '.inherited.session == "one" and .shutdown_until == $deadline[0] and .until == .since+120 and .launches == {device:"boot"}' android.lock/holder
"""
            subprocess.run(["bash", "-c", reservation_functions() + "\n" + script,
                            "transfer", str(remaining)], cwd=self.s.home, check=True)

    def test_late_launch_prevents_empty_takeover(self):
        script = """
hold_holder() { echo '{}'; }
stop_held_group() { return 0; }
hold_create() { mkdir "$@"; }
mkdir() { command mkdir "$@" && echo '{"lease":{"pid":42}}' >record; }
hold_take_over android android.lock '{}' own record && exit 1
test -f record && test -f android.lock/holder && test ! -d android.lock.taking
"""
        subprocess.run(["bash", "-c", reservation_functions() + "\n" + script],
                       cwd=self.s.home, check=True)

    def test_inherited_lease_cannot_authorize_successor_session(self):
        self.tick(1)
        self.initial.update(session="other", shutdown_until=20)
        self.s.manual_session.return_value = "other"
        self.s.save(self.holder, self.initial)
        self.assertEqual(self.s.exclusive("android", self.record, "recover", self.initial), 3)
        self.s.shutdown.assert_not_called()
        self.assertTrue(self.record.exists())

    def test_dead_runner_allows_original_session_only(self):
        self.tick(1)
        self.assertEqual(self.s.exclusive("android", self.record, "recover", self.initial), 3)
        self.initial["shutdown_until"] = 20
        self.s.save(self.holder, self.initial)
        self.assertEqual(self.s.exclusive("android", self.record, "recover"), 3)
        self.s.manual_session.return_value = "other"
        self.assertEqual(self.s.exclusive("android", self.record, "recover", self.initial), 3)
        self.s.manual_session.return_value = "one"
        self.s.runner_gone.return_value = False
        self.assertEqual(self.s.exclusive("android", self.record, "recover", self.initial), 75)
        self.s.runner_gone.return_value = True
        with patch.object(self.s, "group_done", return_value=False):
            self.assertEqual(self.s.exclusive("android", self.record, "recover", self.initial), 75)
        self.s.shutdown.assert_not_called()
        self.assertEqual(self.s.exclusive("android", self.record, "recover", self.initial), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(self.holder.parent.exists())
        self.assertFalse(self.record.exists())

    def test_recovery_rechecks_original_boot_and_deadline(self):
        self.tick(1)
        self.initial.update(shutdown_until=15, until=25)
        self.s.save(self.holder, self.initial)
        data = self.s.json.loads(self.record.read_text())
        self.s.save(self.record, dict(data, proof={"emulator-5554": "replacement"}))
        self.assertEqual(self.s.exclusive("android", self.record, "recover", self.initial), 3)
        self.s.save(self.record, data)
        self.now = 16
        with self.assertRaises(self.s.LeaseEnded):
            self.s.exclusive("android", self.record, "recover", self.initial)
        self.s.shutdown.assert_not_called()
        self.assertTrue(self.holder.exists())
        self.assertTrue(self.record.exists())

    def test_pending_release_cannot_displace_a_new_owner(self):
        self.tick(1)
        self.initial["shutdown_until"] = 60
        pending = self.s.home / "android.pending.test"
        self.s.save(pending, self.initial)
        successor = dict(self.initial, session="other")
        self.s.save(self.holder, successor)
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 75)
        self.assertEqual(self.s.json.loads(self.holder.read_text()), successor)
        self.holder.unlink()
        self.holder.parent.rmdir()
        self.s.manual_session.return_value = "other"
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 3)
        self.assertFalse(self.holder.exists())
        self.s.manual_session.return_value = "one"
        self.now = 61
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 3)
        self.assertFalse(self.holder.exists())
        self.assertTrue(pending.exists())
        self.s.shutdown.assert_not_called()

    def test_pending_release_restores_exact_proofs_only_while_idle(self):
        self.tick(1)
        self.initial["shutdown_until"] = 60
        pending = self.s.home / "android.pending.test"
        self.s.save(pending, self.initial)
        self.holder.unlink()
        self.holder.parent.rmdir()
        self.now = 30
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 0)
        self.assertFalse(pending.exists())
        self.s.shutdown.assert_called_once()
        self.assertFalse(self.holder.parent.exists())

    def test_recovery_never_redirects_to_successor(self):
        self.tick(1)
        pending = self.s.home / "android.pending.test"
        self.s.save(pending, self.initial)
        data = self.s.json.loads(self.record.read_text())
        self.s.save(self.record, dict(data, lease=dict(self.lease, pid=999)))
        self.s.manual_session.return_value = "other"
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 3)
        self.assertTrue(pending.exists())
        self.s.manual_session.return_value = "one"
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 3)
        self.assertEqual(self.s.json.loads(pending.read_text()), self.initial)
        self.assertEqual(self.s.exclusive("android", self.record, "recover",
                                          dict(self.initial, pid=999)), 3)
        self.s.shutdown.assert_not_called()
        self.assertTrue(self.holder.exists())

    def test_recovery_after_temporary_lease_mismatch(self):
        pending = self.displaced()
        self.initial["shutdown_until"] = 60
        self.s.save(pending, self.initial)
        data = self.s.json.loads(self.record.read_text())
        self.s.save(self.record, dict(data, lease=dict(self.lease, pid=999)))
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 3)
        self.s.shutdown.assert_not_called()
        self.s.save(self.record, data)
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(pending.exists())

    def test_missing_inventory_after_short_run_waits_outside_slot(self):
        self.tick(1)
        self.initial["shutdown_until"] = 33
        self.s.save(self.holder, self.initial)
        hidden = self.record.rename(self.s.home / "hidden")
        self.now = 20
        def restore(elapsed):
            self.assertFalse((self.s.home / "android.lock.taking").exists())
            self.s.shutdown.assert_not_called()
            self.tick(elapsed)
            if self.now >= 24 and hidden.exists():
                hidden.rename(self.record)
        self.s.time.sleep.side_effect = restore
        self.assertEqual(self.watch(), 0)
        self.s.shutdown.assert_called_once()

    def test_late_inventory_cannot_extend_manual_authority(self):
        self.tick(1)
        self.initial["shutdown_until"] = 26
        self.s.save(self.holder, self.initial)
        hidden = self.record.rename(self.s.home / "hidden")
        self.now = 20
        def wake(elapsed):
            self.assertFalse((self.s.home / "android.lock.taking").exists())
            self.s.shutdown.assert_not_called()
            self.assertEqual(self.s.json.loads(self.holder.read_text()), self.initial)
            self.tick(elapsed)
            if self.now >= 30:
                hidden.rename(self.record)
        self.s.time.sleep.side_effect = wake
        self.assertEqual(self.watch(), 0)
        self.assertGreaterEqual(self.now, 30)
        self.s.shutdown.assert_called_once()

    def test_permanent_inventory_loss_leaves_receipt_without_polling_forever(self):
        receipt = self.displaced()
        self.record.unlink()
        def wake(elapsed):
            self.assertFalse(self.holder.parent.exists())
            self.assertFalse((self.s.home / "android.lock.taking").exists())
            self.assertGreater(elapsed, 0)
            self.now += elapsed
            self.assertLessEqual(self.now, 90)
        self.s.time.sleep.side_effect = wake
        self.assertEqual(self.watch(), 3)
        self.assertTrue(receipt.exists())
        self.s.shutdown.assert_not_called()

    def late_inventory(self, displaced, confirmed=False):
        if displaced:
            receipt = self.displaced()
        else:
            self.tick(1)
            self.initial["shutdown_until"] = 13
            self.s.save(self.holder, self.initial)
            self.now = 30
            receipt = self.holder
        if confirmed:
            self.s.save(receipt, dict(self.initial, shutdowns=self.initial["launches"]))
        hidden = self.record.rename(self.s.home / "hidden")
        def wait(elapsed):
            self.now += elapsed
            self.assertLessEqual(self.now, 90)
            self.s.shutdown.assert_not_called()
        self.s.time.sleep.side_effect = wait
        self.assertEqual(self.watch(), 3)
        hidden.rename(self.record)
        return receipt, self.s.json.loads(receipt.read_text())

    def test_original_session_resumes_only_expiry_cleanup_after_watcher_exit(self):
        receipt, held = self.late_inventory(True)
        self.s.manual_session.return_value = "other"
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 3)
        self.s.manual_session.return_value = "one"
        self.holder.parent.mkdir()
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 75)
        self.holder.parent.rmdir()
        self.s.shutdown.assert_not_called()
        self.assertEqual(held["shutdown_until"], 13)
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(receipt.exists())

    def test_late_confirmed_row_finishes_without_a_second_shutdown(self):
        receipt, held = self.late_inventory(True, confirmed=True)
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 0)
        self.s.shutdown.assert_not_called()
        self.assertFalse(receipt.exists())
        self.assertFalse(self.record.exists())

    def test_changed_terminal_receipt_survives_reacquisition(self):
        receipt, held = self.late_inventory(True)
        held["shutdowns"] = {}
        self.s.save(receipt, held)
        self.record.unlink()
        takeover = self.s.takeover
        replacement = dict(held, until=held["until"] + 1)
        def change(path, mode):
            if self.s.takeover.call_count == 2:
                self.s.save(receipt, replacement)
            return takeover(path, mode)
        with patch.object(self.s, "takeover", side_effect=change):
            self.assertEqual(self.s.restore("android", self.record, receipt, held), 3)
            self.assertEqual(self.s.takeover.call_count, 2)
        self.assertEqual(self.s.json.loads(receipt.read_text()), replacement)
        self.s.shutdown.assert_not_called()

    def test_damaged_inventory_does_not_consume_original_watch(self):
        receipt = self.displaced()
        data = self.s.json.loads(self.record.read_text())
        for broken in (dict(data, proof={}), dict(data, proof=None),
                       dict(data, devices=None), dict(data, devices=[{}]),
                       dict(data, checkout=None), [], None, "{"):
            with self.subTest(broken=broken):
                self.s.save(receipt, self.initial)
                if isinstance(broken, str):
                    self.record.write_text(broken)
                else:
                    self.s.save(self.record, broken)
                self.assertEqual(self.watch(), 3)
                held = self.s.json.loads(receipt.read_text())
                self.assertEqual(held.get("deferred_watch"), self.expected)
                self.s.shutdown.assert_not_called()
        self.s.save(self.record, dict(data, proof={"emulator-5554": "replacement"}))
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 3)
        self.s.shutdown.assert_not_called()
        self.s.save(self.record, data)
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 0)
        self.s.shutdown.assert_called_once()

    def test_incomplete_inventory_can_return_after_watcher_exit(self):
        self.check_inventory_return(120, 13, 31)

    def check_inventory_return(self, run, manual, returned):
        receipt = self.displaced()
        self.initial.update(until=run, shutdown_until=manual)
        self.s.save(receipt, self.initial)
        data = self.s.json.loads(self.record.read_text())
        self.s.save(self.record, dict(data, devices=[], proof={}))
        self.assertEqual(self.watch(), 3)
        self.s.shutdown.assert_not_called()
        self.assertLessEqual(self.now, returned)
        self.now = returned
        self.s.save(self.record, data)
        held = self.s.json.loads(receipt.read_text())
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 0)
        self.s.shutdown.assert_called_once()

    def test_inventory_returns_between_deadlines(self):
        self.check_inventory_return(17, 1800, 60)

    def test_inventory_returns_after_both_deadlines(self):
        self.check_inventory_return(17, 1800, 1801)

    def test_malformed_job_cannot_enable_manual_release(self):
        receipt = self.displaced()
        for marker in (False, "", None, 1, "wrong"):
            with self.subTest(marker=marker):
                held = dict(self.initial, shutdown_until=50, deferred_watch=marker)
                self.s.save(receipt, held)
                self.assertEqual(self.s.restore("android", self.record, receipt, held), 3)
                self.s.shutdown.assert_not_called()
                self.assertTrue(receipt.exists())

    def test_unrelated_returned_inventory_preserves_deferred_job(self):
        receipt, held = self.late_inventory(True)
        data = self.s.json.loads(self.record.read_text())
        data["lease"]["pid"] += 1
        self.s.save(self.record, data)
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 3)
        self.s.shutdown.assert_not_called()
        self.assertEqual(self.s.json.loads(receipt.read_text()), held)

    def test_expiry_retry_cannot_follow_a_replacement_after_watcher_exit(self):
        receipt, held = self.late_inventory(True)
        data = self.s.json.loads(self.record.read_text())
        data["proof"]["emulator-5554"] = "new"
        self.s.save(self.record, data)
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 3)
        self.s.shutdown.assert_not_called()
        self.assertTrue(receipt.exists())

    def test_watcher_exit_with_undisplaced_holder(self):
        receipt, held = self.late_inventory(False)
        self.assertEqual(self.s.exclusive("android", self.record, "recover", held), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(receipt.exists())

    def test_completed_missing_inventory_cannot_finish_in_replaced_checkout(self):
        receipt = self.displaced()
        self.s.save(receipt, dict(self.initial, shutdowns={}))
        self.record.unlink()
        self.s.checkout_identity.return_value = ["other"]
        with patch.object(self.s, "takeover", wraps=self.s.takeover) as takeover:
            self.s.checkout_identity.side_effect = [["other"], AssertionError("repeated acquisition")]
            self.assertEqual(self.watch(), 3)
            self.assertLessEqual(takeover.call_count, 1)
        self.assertTrue(receipt.exists())
        self.s.shutdown.assert_not_called()

    def test_missing_inventory_after_expiry_stops_when_checkout_changes(self):
        receipt = self.displaced()
        self.record.unlink()
        def wake(elapsed):
            self.assertFalse(self.holder.parent.exists())
            self.assertFalse((self.s.home / "android.lock.taking").exists())
            self.tick(elapsed)
            self.s.checkout_identity.return_value = ["other"]
        self.s.time.sleep.side_effect = wake
        self.assertEqual(self.watch(), 3)
        self.assertGreater(self.now, 30)
        self.assertTrue(receipt.exists())
        self.s.shutdown.assert_not_called()

    def test_displaced_late_inventory_rechecks_proof(self):
        receipt = self.displaced()
        data = self.s.json.loads(self.record.read_text())
        self.record.unlink()
        def replace(elapsed):
            self.tick(elapsed)
            data["proof"]["emulator-5554"] = "replacement"
            self.s.save(self.record, data)
        self.s.time.sleep.side_effect = replace
        self.assertEqual(self.watch(), 3)
        self.assertTrue(self.record.exists())
        self.assertTrue(receipt.exists())
        self.s.shutdown.assert_not_called()

    def test_missing_record_keeps_recovery_receipt(self):
        self.tick(1)
        self.initial["shutdown_until"] = 60
        pending = self.s.home / "android.pending.test"
        self.s.save(pending, self.initial)
        self.record.unlink()
        self.assertEqual(self.s.restore("android", self.record, pending, self.initial), 3)
        self.assertTrue(pending.exists())
        self.s.shutdown.assert_not_called()

    def displaced(self):
        self.tick(1)
        self.initial["shutdown_until"] = 13
        self.now = 30
        receipt = self.s.home / "android.pending.test"
        self.s.save(receipt, self.initial)
        self.holder.unlink()
        self.holder.parent.rmdir()
        return receipt

    def late_takeover(self, replacement=False):
        receipt = self.displaced()
        hidden = self.record.rename(self.s.home / "hidden")
        taking = self.s.home / "android.lock.taking"
        taking.mkdir()
        def wake(elapsed):
            self.now += elapsed
            self.assertLess(self.now, 185)
            self.assertFalse(self.holder.parent.exists())
            self.s.shutdown.assert_not_called()
            if self.now >= 165 and taking.exists():
                if replacement:
                    self.s.save(receipt, dict(self.initial, session="other"))
                taking.rmdir()
        self.s.time.sleep.side_effect = wake
        with patch.object(self.s, "retire"):
            self.assertEqual(self.watch(), 3)
        if taking.exists():
            wake(165 - self.now)
        hidden.rename(self.record)
        return receipt, self.s.json.loads(receipt.read_text())

    def test_late_takeover_preserves_retry_after_prolonged_contention(self):
        receipt, held = self.late_takeover()
        self.assertEqual(held.get("deferred_watch"), self.expected)
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(receipt.exists())

    def test_late_takeover_retries_a_failed_handoff_write_outside_the_slot(self):
        save = self.s.save
        failures = []
        def flaky(path, data):
            if "deferred_watch" in data and not failures:
                failures.append(path)
                raise OSError("no space")
            save(path, data)
        with patch.object(self.s, "save", side_effect=flaky):
            receipt, held = self.late_takeover()
        self.assertEqual(failures, [receipt])
        self.assertEqual(held.get("deferred_watch"), self.expected)
        self.assertEqual(self.s.restore("android", self.record, receipt, held), 0)
        self.s.shutdown.assert_called_once()

    def test_late_takeover_cannot_delegate_to_a_replacement(self):
        receipt, held = self.late_takeover(replacement=True)
        self.assertEqual(held["session"], "other")
        self.assertNotIn("deferred_watch", held)
        self.s.shutdown.assert_not_called()

    def test_expiry_retry_yields_platform_during_backoff(self):
        receipt = self.displaced()
        owned = self.holder.parent
        self.s.shutdown.side_effect = [OSError("offline"), None]
        def wake(elapsed):
            self.assertFalse(owned.exists())
            self.assertFalse((self.s.home / "android.lock.taking").exists())
            self.assertTrue(receipt.exists())
            self.tick(elapsed)
        self.s.time.sleep.side_effect = wake
        self.assertEqual(self.watch(), 0)
        self.assertEqual(self.s.shutdown.call_count, 2)
        self.assertFalse(receipt.exists())
        self.assertFalse(owned.exists())

    def test_expiry_retry_leaves_successor_untouched(self):
        receipt = self.displaced()
        self.holder.parent.mkdir()
        successor = dict(self.initial, session="other", pid=888)
        self.s.save(self.holder, successor)
        def release(elapsed):
            self.assertTrue(receipt.exists())
            self.assertEqual(self.s.json.loads(self.holder.read_text()), successor)
            self.s.shutdown.assert_not_called()
            self.holder.unlink()
            self.holder.parent.rmdir()
            self.tick(elapsed)
        self.s.time.sleep.side_effect = release
        self.assertEqual(self.watch(), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(receipt.exists())

    def test_displaced_proof_does_not_authorize_another_launch(self):
        receipt = self.displaced()
        data = self.s.json.loads(self.record.read_text())
        self.s.save(self.record, dict(data, proof={"emulator-5554": "replacement"}))
        self.assertEqual(self.watch(), 3)
        self.assertTrue(receipt.exists())
        self.s.shutdown.assert_not_called()

    def test_failed_manual_recovery_remains_available_to_expiry_watcher(self):
        receipt = self.displaced()
        held = dict(self.initial, shutdown_until=35)
        self.s.save(receipt, held)
        self.s.shutdown.side_effect = [OSError("offline"), None]
        with self.assertRaises(ValueError):
            self.s.restore("android", self.record, receipt, held)
        self.assertTrue(receipt.exists())
        self.assertFalse(self.holder.parent.exists())
        self.now = 36
        self.assertEqual(self.watch(), 0)
        self.assertFalse(receipt.exists())

    def test_displaced_watcher_recognizes_targeted_successor(self):
        receipt = self.displaced()
        self.holder.parent.mkdir()
        successor = dict(kind="simulators", token="other", until=80)
        self.s.save(self.holder, successor)
        def release(elapsed):
            self.assertEqual(self.s.json.loads(self.holder.read_text()), successor)
            self.s.shutdown.assert_not_called()
            self.holder.unlink()
            self.holder.parent.rmdir()
            self.tick(elapsed)
        self.s.time.sleep.side_effect = release
        self.assertEqual(self.watch(), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(receipt.exists())

    def test_manual_watcher_survives_missing_inventory_before_transfer(self):
        s = self.s
        self.initial["watched"] = {"emulator-5554": "old"}
        self.initial["until"] = 20
        s.save(self.holder, self.initial)
        hidden = self.record.rename(s.home / "hidden")
        def restore_then_transfer(elapsed):
            if hidden.exists():
                s.shutdown.assert_not_called()
                hidden.rename(self.record)
            self.tick(elapsed)
        s.time.sleep.side_effect = restore_then_transfer
        self.assertEqual(self.watch(), 0)
        s.shutdown.assert_called_once()
        self.assertFalse(self.holder.exists())

    def test_failed_inventory_save_cannot_strand_other_manual_launch(self):
        s = self.s
        data = s.json.loads(self.record.read_text())
        data["devices"].append("emulator-5556")
        data["proof"]["emulator-5556"] = "second"
        s.save(self.record, data)
        s.save(self.holder, dict(self.initial, watched=data["proof"]))
        save = s.save
        def fail(path, entry):
            if path == self.record:
                raise OSError("no space")
            save(path, entry)
        with patch.object(s, "save", side_effect=fail), self.assertRaises(OSError):
            s.manual("off", "android", self.record, "emulator-5554", "", "platform")
        s.manual("off", "android", self.record, "emulator-5556", "", "platform")
        self.assertEqual([call.args[1] for call in s.shutdown.call_args_list],
                         ["emulator-5554", "emulator-5556"])

    def test_retry_after_holder_write_fails_during_partial_release(self):
        s = self.s
        data = s.json.loads(self.record.read_text())
        data["devices"].append("emulator-5556")
        data["proof"]["emulator-5556"] = "second"
        s.save(self.record, data)
        s.save(self.holder, dict(self.initial, watched=data["proof"]))
        s.shutdown.side_effect = [None, OSError("offline"), None]
        save = s.save
        def fail(path, entry):
            if path == self.holder:
                raise OSError("full")
            save(path, entry)
        with patch.object(s, "save", side_effect=fail), self.assertRaisesRegex(OSError, "full"):
            s.exclusive("android", self.record, "now")
        self.assertEqual(s.exclusive("android", self.record, "now"), 0)
        self.assertEqual([call.args[1] for call in s.shutdown.call_args_list],
                         ["emulator-5554", "emulator-5556", "emulator-5556"])
        self.assertFalse(self.record.exists())

    def test_retry_after_holder_write_fails_on_last_manual_off(self):
        s = self.s
        s.save(self.holder, dict(self.initial, watched={"emulator-5554": "old"}))
        save = s.save
        def fail(path, entry):
            if path == self.holder:
                raise OSError("full")
            save(path, entry)
        with patch.object(s, "save", side_effect=fail), self.assertRaisesRegex(OSError, "full"):
            s.manual("off", "android", self.record, "emulator-5554", "", "platform")
        self.assertEqual(s.exclusive("android", self.record, "now"), 0)
        self.assertFalse(self.record.exists())
        s.shutdown.assert_called_once()

    def test_partial_manual_release_retains_only_the_unfinished_device(self):
        s = self.s
        data = s.json.loads(self.record.read_text())
        data["devices"].append("emulator-5556")
        data["proof"]["emulator-5556"] = "second"
        s.save(self.record, data)
        s.save(self.holder, dict(self.initial, watched=data["proof"]))
        s.shutdown.side_effect = [None, OSError("offline"), None]
        with self.assertRaisesRegex(ValueError, "retry cleanup"):
            s.exclusive("android", self.record, "now")
        self.assertEqual(s.json.loads(self.holder.read_text())["watched"], {"emulator-5556": "second"})
        self.assertEqual(s.exclusive("android", self.record, "now"), 0)
        self.assertEqual(s.json.loads(self.holder.read_text())["watched"], {})
        self.assertEqual([call.args[1] for call in s.shutdown.call_args_list],
                         ["emulator-5554", "emulator-5556", "emulator-5556"])

    def test_displaced_partial_release_retries_only_the_busy_launch(self):
        receipt = self.displaced()
        launches = {"emulator-5554": "old", "emulator-5556": "second"}
        self.s.save(receipt, dict(self.initial, launches=launches))
        data = self.s.json.loads(self.record.read_text())
        self.s.save(self.record, dict(data, devices=list(launches), proof=launches))
        self.expected = self.s.watch_id(self.initial, self.lease, launches)
        self.s.shutdown.side_effect = [None, OSError("offline"), None]
        self.assertEqual(self.watch(), 0)
        self.assertEqual([call.args[1] for call in self.s.shutdown.call_args_list],
                         ["emulator-5554", "emulator-5556", "emulator-5556"])
        self.assertFalse(receipt.exists())

    def test_displaced_watcher_rechecks_workers_and_checkout(self):
        receipt = self.displaced()
        def wake(elapsed):
            self.s.shutdown.assert_not_called()
            self.assertFalse(self.holder.parent.exists())
            self.s.checkout_identity.return_value = ["replaced"]
            self.tick(elapsed)
        self.s.time.sleep.side_effect = wake
        with patch.object(self.s, "group_done", side_effect=[False, True, True]):
            self.assertEqual(self.watch(), 3)
        self.s.shutdown.assert_not_called()
        self.assertTrue(receipt.exists())

    def test_absent_emulator_preserves_pending_launch_and_other_ports(self):
        self.s.android_launch = Mock(return_value="new")
        receipt = self.displaced()
        successor = dict(self.initial, kind="agent", pid=456, until=80, since=29)
        self.holder.parent.mkdir()
        self.s.save(self.holder, successor)
        other = self.s.home / "android.booted.next"
        driver = fake_driver()
        driver.check_output.return_value = "List of devices attached\\n\\n"
        with patch.object(self.s, "sp", driver), patch.object(self.s, "launch", return_value="new"):
            self.s.manual("boot", "android", other, "emulator-5556", "Test", "platform")
            self.assertTrue(receipt.exists())
            self.assertTrue(self.record.exists())
            with self.assertRaises(ValueError):
                self.s.manual("boot", "android", other, "emulator-5554", "Test", "platform")
        self.holder.unlink()
        self.holder.parent.rmdir()
        self.assertEqual(self.watch(), 0)
        self.s.shutdown.assert_called_once()
        self.assertEqual(self.s.shutdown.call_args.args[1], "emulator-5554")
        self.assertEqual(self.s.json.loads(other.read_text())["devices"], ["emulator-5556"])

    def test_unbound_transfer_retires_only_after_confirmed_stop(self):
        s = self.s
        key = str(s.uuid.UUID(int=1))
        record = s.home / "ios.booted.test"
        pending = s.home / "ios.pending.test"
        held = dict(self.initial, kind="run", inherited=self.lease, pid=123)
        data = dict(root=s.root, checkout=["same"], lease=self.lease,
                    devices=[key], proof={key: ["original"]})
        s.save(pending, held)
        def retry():
            return s.restore("ios", record, pending, held)
        with patch.object(s, "inventory", return_value={key: ("ios", {"state": "Shutdown"})}) as devices:
            for changed in (dict(data, devices=[]), dict(data, checkout=["other"]),
                            dict(data, proof={}), dict(data, lease=dict(self.lease, pid=1))):
                s.save(record, changed)
                self.assertEqual(retry(), 3)
                self.assertTrue(pending.exists())
            s.save(record, data)
            s.runner_gone.return_value = False
            self.assertEqual(retry(), 3)
            s.runner_gone.return_value = True
            devices.return_value[key][1]["state"] = "Booted"
            self.assertEqual(retry(), 3)
            self.assertTrue(record.exists())
            self.assertTrue(pending.exists())
            devices.return_value[key][1]["state"] = "Shutdown"
            self.assertEqual(retry(), 0)
            self.assertFalse(pending.exists())
            self.assertFalse(record.exists())
        s.shutdown.assert_not_called()

    def test_old_android_record_needs_a_verified_new_boot_on_the_same_port(self):
        s = self.s
        key = "emulator-5554"
        old = dict(boot=str(s.uuid.UUID(int=1)), tag="a"*32)
        data = dict(root=s.root, checkout=["same"], lease=dict(pid=1, pid_started="then", since=1),
                    devices=[key], proof={key: old})
        s.sp = fake_driver()
        s.sp.Popen.return_value.pid = 6543
        s.sp.Popen.return_value.poll.return_value = None
        def read(command, **kw):
            if command == ["adb", "devices"]:
                return "List of devices attached\\n"
            if command[-1] == "qemu.review":
                return s.sp.Popen.call_args.args[0][-1].split("=")[1]
            return str(s.uuid.UUID(int=2))
        s.sp.check_output.side_effect = read
        def boot():
            s.manual("boot", "android", self.record, key, "Test", "platform")
        for changed in (dict(data, checkout=["other"]), dict(data, root="/other"),
                        dict(data, proof={key: dict(old, pgid=None)}),
                        dict(data, devices=[key, "emulator-5556"]),
                        dict(data, proof={key: dict(old, tag="")})):
            s.save(self.record, changed)
            with self.assertRaises(ValueError):
                boot()
            self.assertEqual(s.json.loads(self.record.read_text()), changed)
        s.sp.Popen.assert_not_called()
        s.save(self.record, data)
        with patch.object(s, "android_launch", return_value=old), self.assertRaises(ValueError):
            boot()
        self.assertEqual(s.json.loads(self.record.read_text()), data)
        s.sp.Popen.return_value.terminate.assert_called_once()
        boot()
        fresh = s.json.loads(self.record.read_text())
        self.assertEqual(fresh["lease"], self.lease)
        self.assertNotEqual(fresh["proof"][key]["tag"], old["tag"])
        self.assertEqual(fresh["proof"][key]["pgid"], 6543)
        self.assertFalse(any(c.args[0][-1] == "kill" for c in s.sp.run.call_args_list))

    def test_old_android_pending_receipt_survives_failed_replacement(self):
        self.recover_replacement("release")

    def test_manual_off_finishes_interrupted_upgrade(self):
        self.recover_replacement("off")

    def recover_replacement(self, action):
        s = self.s
        key = "emulator-5554"
        prior = dict(self.initial, kind="run", pid=123, inherited=dict(self.lease, pid=1))
        old = dict(boot=str(s.uuid.UUID(int=1)), tag="a"*32)
        new = dict(boot=str(s.uuid.UUID(int=2)), tag="b"*32, pgid=6543)
        data = dict(root=s.root, checkout=["same"], lease=prior["inherited"],
                    devices=[key], proof={key: old})
        receipt = s.home / "android.pending.test"
        s.save(self.record, data)
        s.sp = fake_driver()
        def boot():
            s.manual("boot", "android", self.record, key, "Test", "platform")
        with patch.object(s, "launch", side_effect=[ValueError("port busy"), new]) as start, \
                patch.object(s, "android_launch", return_value=dict(boot=new["boot"], tag=new["tag"])):
            for changed in (dict(prior, session="other"), dict(prior, checkout=["other"]),
                            dict(prior, inherited=self.lease), dict(prior, launches={key: new})):
                s.save(receipt, changed)
                with self.assertRaises(ValueError):
                    boot()
                self.assertEqual(s.json.loads(receipt.read_text()), changed)
            start.assert_not_called()
            s.save(receipt, prior)
            with self.assertRaisesRegex(ValueError, "port busy"):
                boot()
            self.assertEqual(s.json.loads(receipt.read_text()), prior)
            self.assertEqual(s.json.loads(self.record.read_text()), data)
            boot()
            self.assertFalse(receipt.exists())
        s.shutdown.assert_not_called()
        # Simulate interruption after the new boot was written but before
        # removing the old receipt. Retry must consume only that receipt.
        s.save(receipt, prior)
        if action == "off":
            s.manual("off", "android", self.record, key, "", "platform")
        else:
            self.assertEqual(s.exclusive("android", self.record, "now"), 0)
        self.assertFalse(receipt.exists())
        s.shutdown.assert_called_once()
        self.assertEqual(s.shutdown.call_args.args[2], new)

    def test_failed_replace_leaves_no_phantom_device_record(self):
        before = self.record.read_bytes()
        with patch.object(Path, "replace", side_effect=OSError("disk full")), self.assertRaises(OSError):
            self.s.save(self.record, {"devices": []})
        self.assertEqual(self.record.read_bytes(), before)
        self.assertEqual(list(self.s.home.glob("android.booted.*")), [self.record])

    def test_missing_emulator_binary_restores_inventory_without_probing_port(self):
        s = self.s
        s.sp = fake_driver()
        s.sp.check_output.return_value = "List of devices attached\n"
        s.sp.Popen.side_effect = FileNotFoundError("emulator")
        before = self.record.read_bytes()
        with self.assertRaises(FileNotFoundError):
            s.manual("boot", "android", self.record, "emulator-5556", "Test", "platform")
        self.assertEqual(self.record.read_bytes(), before)
        s.shutdown.assert_not_called()
        s.sp.check_output.assert_called_once()

    def test_failed_emulator_retires_only_after_its_group_and_serial_disappear(self):
        s = self.s
        s.shutdown = self.shutdown
        s.sp = fake_driver()
        s.sp.Popen.return_value.pid = 6543
        s.sp.Popen.return_value.poll.return_value = 1
        s.sp.run.side_effect = OSError("boot timeout")
        first, second = "emulator-5554", "emulator-5556"
        s.save(self.holder, dict(self.initial, watched={first: "old"}))
        s.sp.check_output.return_value = "List of devices attached\n"
        with patch.object(s.os, "killpg") as group, \
                patch.object(s, "android_launch", side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                s.manual("boot", "android", self.record, second, "Test", "platform")
            data = s.json.loads(self.record.read_text())
            self.assertEqual(data["proof"][second]["pgid"], 6543)
            group.side_effect = ProcessLookupError
            s.sp.check_output.return_value += second + " offline\n"
            with self.assertRaises(ValueError):
                s.manual("off", "android", self.record, second, "", "platform")
            s.sp.check_output.return_value = "List of devices attached\n"
            s.manual("off", "android", self.record, second, "", "platform")
        self.assertEqual(s.json.loads(self.record.read_text())["devices"], [first])
        self.assertEqual(s.sp.run.call_count, 1)

    def expired_boot(self, replace):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        record = s.home / "ios.booted.test"
        holder = s.home / "ios.lock/holder"
        holder.parent.mkdir()
        s.save(holder, self.initial)
        s.inventory = Mock(return_value={key: ("runtime", dict(state="Shutdown", isAvailable=True))})
        s.check_temporary_owner = Mock()
        s.has_capacity = Mock(return_value=True)
        s.sp = fake_driver()

        def during_boot(cmd, **kwargs):
            self.assertEqual(cmd, ["xcrun", "simctl", "boot", key])
            self.now = 13
            if replace:
                s.save(holder, dict(self.initial, session="other", until=25))

        s.sp.run.side_effect = during_boot
        with self.assertRaises(s.LeaseEnded):
            s.manual("boot", "ios", record, key, "", "platform")
        s.shutdown.assert_not_called()
        s.sp.run.assert_called_once()
        held = s.json.loads(holder.read_text())
        if replace:
            s.sp.Popen.assert_not_called()
            self.assertEqual(held, dict(self.initial, session="other", until=25))
        else:
            s.sp.Popen.assert_called_once()
            data = s.json.loads(record.read_text())
            self.assertTrue(s.matches_watch(held, data))
            self.assertEqual(held["until"], 12)
            tag = data["proof"][key]["pending"]
            self.assertEqual(tag, s.sp.run.call_args.kwargs["env"]["SIMCTL_CHILD_REVIEW_BOOT_ID"])
            s.inventory.return_value[key][1].update(state="Booted", udid=key, name="Phone",
                                                    deviceTypeIdentifier="Model", lastBootedAt="2025-03-01T10:00:00Z")
            s.boot_tag = Mock(return_value=tag)
            s.shutdown = self.shutdown
            s.sp.run.reset_mock(side_effect=True)
            watcher = s.sp.Popen.call_args.args[0][-1]
            token = s.sp.Popen.return_value.stdin.write.call_args.args[0]
            self.assertEqual(s.exclusive("ios", record, "watch", (watcher, token)), 0)
            s.sp.run.assert_called_once()
            self.assertEqual(s.sp.run.call_args.args[0], ["xcrun", "simctl", "shutdown", key])

    def android_wait(self, transfer):
        s = self.s
        s.sp = fake_driver()
        s.sp.check_output.return_value = "List of devices attached\n"
        child = s.sp.Popen.return_value
        child.pid = 6543
        child.poll.return_value = None
        def during_wait(command, **kwargs):
            if transfer:
                s.save(self.holder, dict(self.initial, session="other", until=25))
            else:
                self.now = 13
            raise subprocess.TimeoutExpired(command, kwargs["timeout"])
        s.sp.run.side_effect = during_wait
        key = "emulator-5556"
        with self.assertRaises(s.LeaseEnded):
            s.manual("boot", "android", self.record, key, "Test", "platform")
        child.terminate.assert_not_called()
        s.shutdown.assert_not_called()
        self.assertLessEqual(s.sp.run.call_args.kwargs["timeout"], 1)
        holder = s.json.loads(self.holder.read_text())
        if transfer:
            self.assertEqual(holder["session"], "other")
            self.assertEqual(s.sp.Popen.call_count, 1)
        else:
            data = s.json.loads(self.record.read_text())
            self.assertTrue(s.matches_watch(holder, data))
            self.assertEqual(data["proof"][key]["pgid"], 6543)
            self.assertEqual(s.sp.Popen.call_count, 2)

    def test_expiry_before_emulator_registration_preserves_group_for_recovery(self):
        s = self.s
        s.sp = fake_driver()
        s.sp.check_output.return_value = "List of devices attached\n"
        child, watcher = Mock(pid=6543), Mock(pid=7000)
        child.poll.return_value = 1
        def spawn(command, **kwargs):
            if command[0] == "emulator":
                self.now = 13
                return child
            return watcher
        s.sp.Popen.side_effect = spawn
        key = "emulator-5556"
        with self.assertRaises(s.LeaseEnded):
            s.manual("boot", "android", self.record, key, "Test", "platform")
        child.terminate.assert_not_called()
        s.sp.run.assert_not_called()
        data = s.json.loads(self.record.read_text())
        held = s.json.loads(self.holder.read_text())
        self.assertTrue(s.matches_watch(held, data))
        self.assertEqual(data["proof"][key].get("pgid"), child.pid)
        with patch.object(s.os, "killpg", side_effect=ProcessLookupError):
            self.assertTrue(s.android_stopped(key, data["proof"][key]))

    def test_android_wait_expiry_leaves_recovery_to_watcher(self):
        self.android_wait(False)

    def test_android_wait_transfer_cannot_terminate_or_adopt(self):
        self.android_wait(True)

    def test_expired_boot_registers_recovery(self):
        self.expired_boot(False)

    def test_expired_boot_cannot_register_for_another_holder(self):
        self.expired_boot(True)

    def test_unreachable_second_boot_preserves_cleanup_of_first(self):
        s = self.s
        first, second = "emulator-5554", "emulator-5556"
        s.save(self.holder, dict(self.initial, watched={first: "old"}))
        s.sp = fake_driver()
        def fail(*args):
            args[-2]()
            args[-1](None)
            raise OSError("boot failed")
        s.shutdown = self.shutdown
        with patch.object(s, "launch", side_effect=fail), \
                patch.object(s, "android_launch", side_effect=OSError("offline")), \
                self.assertRaises(OSError):
            s.manual("boot", "android", self.record, second, "Test", "platform")
        data = s.json.loads(self.record.read_text())
        held = s.json.loads(self.holder.read_text())
        self.assertTrue(s.matches_watch(held, data))
        self.assertIn("pending", data["proof"][second])
        s.sp.run.assert_not_called()
        s.shutdown = Mock()
        s.manual("off", "android", self.record, first, "", "platform")
        self.assertEqual(s.shutdown.call_args.args[:3], ("android", first, "old"))
        self.assertEqual(s.json.loads(self.record.read_text())["devices"], [second])
        # A replacement serial must not receive the old shutdown.
        s.shutdown = self.shutdown
        with patch.object(s, "android_launch", return_value={"tag": "replacement"}):
            s.manual("off", "android", self.record, second, "", "platform")
        s.sp.run.assert_not_called()
        self.assertFalse(self.record.exists())

    def test_watch_retries_offline_launch_without_repeating_first_stop(self):
        s = self.s
        first, second = "emulator-5554", "emulator-5556"
        s.save(self.holder, dict(self.initial, watched={first: "old"}))
        s.sp = fake_driver()
        def fail(*args):
            args[-2]()
            args[-1](None)
            raise OSError("boot failed")
        s.shutdown.side_effect = OSError("offline")
        with patch.object(s, "launch", side_effect=fail), self.assertRaises(OSError):
            s.manual("boot", "android", self.record, second, "Test", "platform")
        self.expected = s.sp.Popen.call_args.args[0][-1]
        self.token = s.sp.Popen.return_value.stdin.write.call_args.args[0]
        self.now = 13
        s.shutdown.reset_mock()
        s.shutdown.side_effect = [None, OSError("offline"), None]
        self.assertEqual(self.watch(), 0)
        self.assertEqual([call.args[1] for call in s.shutdown.call_args_list], [first, second, second])
        self.assertFalse(self.record.exists())

    def test_watch_registration_failure_restores_previous_launch_and_watcher(self):
        self.s.android_launch = Mock(return_value="new")
        s = self.s
        before = self.record.read_bytes()
        holder = self.holder.read_bytes()
        s.sp = fake_driver()
        original_save = s.save
        for failure in ("spawn", "holder", "write", "full", "pipe-full"):
            with self.subTest(failure=failure):
                s.sp.Popen.side_effect = OSError("spawn") if failure == "spawn" else None
                child = s.sp.Popen.return_value
                child.stdin.write.side_effect = OSError(failure) if failure in ("write", "pipe-full") else None
                writes = []
                def save(path, data):
                    writes.append(path)
                    if ((failure == "full" and len(writes) >= 2) or
                            (failure == "pipe-full" and len(writes) >= 3)):
                        raise OSError(failure)
                    if failure == "holder" and path == self.holder:
                        raise OSError("holder")
                    original_save(path, data)
                s.shutdown.reset_mock()
                with patch.object(s, "save", side_effect=save), patch.object(s, "launch", return_value="new"), \
                        self.assertRaisesRegex(OSError, failure):
                    s.manual("boot", "android", self.record, "emulator-5556", "Test", "platform")
                s.shutdown.assert_called_once()
                self.assertEqual(s.shutdown.call_args.args[:3], ("android", "emulator-5556", "new"))
                self.assertEqual(self.record.read_bytes(), before)
                self.assertEqual(self.holder.read_bytes(), holder)
                self.assertEqual(list(s.home.glob(".previous-*")), [])
        self.assertEqual(self.watch(), 0)

    def test_no_room_for_previous_inventory_prevents_launch(self):
        s = self.s
        with patch.object(s.os, "link", side_effect=OSError("full")), \
                patch.object(s, "launch") as launch, self.assertRaisesRegex(OSError, "full"):
            s.manual("boot", "android", self.record, "emulator-5556", "Test", "platform")
        launch.assert_not_called()
        self.assertEqual(self.watch(), 0)

    def test_write_failure_returns_only_the_unsaved_new_launch(self):
        s = self.s
        previous = self.record.read_bytes()
        new = "emulator-5556"
        with patch.object(s, "launch", return_value="new"), \
                patch.object(s, "save", side_effect=OSError("disk full")), \
                self.assertRaisesRegex(OSError, "disk full"):
            s.manual("boot", "android", self.record, new, "Test", "platform")
        self.s.shutdown.assert_called_once()
        self.assertEqual(self.s.shutdown.call_args.args[:3], ("android", new, "new"))
        self.assertEqual(self.record.read_bytes(), previous)

    def test_write_failure_cannot_stop_a_successor(self):
        s = self.s
        def fail(*args):
            self.holder.write_text(s.json.dumps(dict(self.initial, session="other")))
            raise OSError("disk full")
        with patch.object(s, "launch", return_value="new"), \
                patch.object(s, "save", side_effect=fail), self.assertRaises((ValueError, OSError)):
            s.manual("boot", "android", self.record, "emulator-5556", "Test", "platform")
        s.shutdown.assert_not_called()

    def test_android_exit_needs_both_group_and_serial_gone(self):
        s = self.s
        serial = "emulator-5554"
        proof = dict(boot=str(s.uuid.uuid4()), tag="b"*32, pgid=6543)
        driver = fake_driver()
        s.sp = driver
        with patch.object(s.os, "killpg", side_effect=ProcessLookupError):
            for listing in ("", "error", "List of devices attached\n" + serial + "\toffline"):
                driver.check_output.return_value = listing
                self.assertFalse(s.stopped_launches("android", [serial], {serial: proof}))
            driver.check_output.return_value = "List of devices attached\n"
            self.assertTrue(s.stopped_launches("android", [serial], {serial: proof}))
            self.shutdown("android", serial, proof)
            driver.run.assert_not_called()
        with patch.object(s.os, "killpg", side_effect=PermissionError):
            self.assertFalse(s.stopped_launches("android", [serial], {serial: proof}))

    def test_android_reuses_serial_after_confirmed_shutdown(self):
        s = self.s
        s.shutdown = self.shutdown
        driver = fake_driver()
        serial = "emulator-5554"
        driver.Popen.return_value.poll.return_value = None
        driver.Popen.return_value.pid = 6543
        launches = []
        def start(command, **kwargs):
            if command[0] == "emulator":
                launches.append(command[-1].split("=")[1])
            return driver.Popen.return_value
        def read(command, **kwargs):
            if command == ["adb", "devices"]:
                return "List of devices attached\\n"
            if command[-1] == "qemu.review":
                return launches[-1]
            self.assertEqual(command[-1], "/proc/sys/kernel/random/boot_id")
            return str(s.uuid.UUID(int=len(launches)))
        driver.Popen.side_effect = start
        driver.check_output.side_effect = read
        self.record.unlink()
        with patch.object(s, "sp", driver), patch.object(s.os, "killpg") as probe:
            s.manual("boot", "android", self.record, serial, "Test", "platform")
            s.manual("booted", "android", self.record, serial, "", "platform")
            data = s.json.loads(self.record.read_text())
            self.assertEqual(data["proof"][serial]["pgid"], 6543)
            self.assertFalse(s.stopped_launches("android", [serial], data["proof"]))
            probe.assert_called_with(6543, 0)
            with patch.object(driver, "check_output", side_effect=subprocess.CalledProcessError(1, "adb")):
                with self.assertRaises(ValueError):
                    s.manual("off", "android", self.record, serial, "", "platform")
            self.assertTrue(self.record.exists())
            s.manual("off", "android", self.record, serial, "", "platform")
            self.assertFalse(self.record.exists())
            s.manual("boot", "android", self.record, serial, "Test", "platform")
        self.assertEqual(len(set(launches)), 2)
        kills = [call.args[0] for call in driver.run.call_args_list if call.args[0][-1] == "kill"]
        self.assertEqual(kills, [["adb", "-s", serial, "emu", "kill"]])
        data = s.json.loads(self.record.read_text())
        self.assertEqual(data["devices"], [serial])
        self.assertEqual(data["proof"][serial]["tag"], launches[-1])

    def test_only_confirmed_stops_allow_reuse(self):
        self.assertTrue(self.s.stopped_launches("android", []))
        self.assertFalse(self.s.stopped_launches("android", ["emulator-5554"]))
        with patch.object(self.s, "inventory", return_value={"a": ("ios", {"state": "Shutdown"})}):
            self.assertTrue(self.s.stopped_launches("ios", ["a"]))
            self.assertFalse(self.s.stopped_launches("ios", ["a", "missing"]))

    def check_recovery_time(self, run, shutdown, exit_at):
        self.tick(1)
        self.initial.update(until=run, shutdown_until=shutdown)
        self.s.save(self.holder, self.initial)
        self.s.runner_gone.side_effect = lambda held: self.now >= exit_at
        self.assertEqual(self.watch(), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(self.holder.parent.exists(), "a finished run still owns the slot")
        earliest = max(min(run, shutdown), exit_at)
        self.assertGreaterEqual(self.now, earliest)
        self.assertLessEqual(self.now, earliest + 2)

    def test_run_expires_before_manual_hold(self):
        self.check_recovery_time(17, 1800, 15)

    def test_manual_hold_expires_before_run(self):
        self.check_recovery_time(120, 17, 15)

    def test_live_runner_outlasts_shorter_run_lease(self):
        self.check_recovery_time(17, 1800, 24)

    def test_expired_inherited_authority_waits_for_watcher(self):
        self.tick(2)
        self.initial.update(pid=self.s.os.getppid(), shutdown_until=12, until=120)
        self.s.save(self.holder, self.initial)
        with self.assertRaises(self.s.LeaseEnded):
            self.s.exclusive("android", self.record, "finish")
        self.s.shutdown.assert_not_called()
        self.assertEqual(self.watch(), 0)
        self.s.shutdown.assert_called_once()

    def test_cleanup_precedes_platform_removal(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(self.record.exists())
        self.assertNotIn("inherited", self.s.json.loads(self.holder.read_text()))

    def test_retry_after_completion_write_failure(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        save = self.s.save
        def fail_holder(path, data):
            if path == self.holder and data.get("shutdowns") == {}:
                raise OSError("busy")
            save(path, data)
        with patch.object(self.s, "save", fail_holder), self.assertRaises(OSError):
            self.s.exclusive("android", self.record, "finish")
        self.assertEqual(self.s.json.loads(self.record.read_text())["devices"], [])
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(self.record.exists())

    def lock_fault(self, operation, replace):
        taking = self.s.home / "android.lock.taking"
        original = getattr(Path, operation)
        injected = False
        def flaky(path, *args, **kwargs):
            nonlocal injected
            if path == taking and not injected:
                injected = True
                if replace:
                    self.initial["session"] = "replacement"
                    self.s.save(self.holder, self.initial)
                raise OSError("transient lock error")
            return original(path, *args, **kwargs)
        with patch.object(Path, operation, flaky):
            self.assertEqual(self.watch(), 3 if replace else 0)
        self.assertTrue(injected)
        self.assertEqual(self.s.shutdown.call_count, 0 if replace else 1)
        self.assertFalse(taking.exists())

    def test_manual_off_survives_expiry_during_shutdown(self):
        import os
        import uuid
        s = self.s
        self.initial["until"] = 73
        holder = s.home / "ios.lock/holder"
        holder.parent.mkdir()
        s.save(holder, self.initial)
        record = s.home / "ios.booted.test"
        a, b = [str(uuid.UUID(int=i)) for i in (1, 2)]
        s.boot_tag = lambda device: "tag-" + device
        inventory = {k: ("runtime", dict(udid=k, name=k, state="Booted", lastBootedAt="2025-03-01T10:00:00Z"))
                     for k in (a, b)}
        data = s.json.loads(self.record.read_text())
        data.update(devices=[a, b], proof={k: s.ios_identity(v) for k, v in inventory.items()})
        s.save(record, data)
        expected = s.watch_id(self.initial, self.lease, data["proof"])
        taking = s.home / "ios.lock.taking"
        calls = []

        def devices(all_devices=False):
            self.assertFalse(all_devices)
            if not calls:
                os.utime(taking, (11, 11))
                self.now += 43
            return inventory

        class Waiting(Exception):
            pass

        def driver(cmd, **kwargs):
            self.assertEqual(cmd[:3], ["xcrun", "simctl", "shutdown"])
            calls.append(cmd[-1])
            if len(calls) == 1:
                self.now += 22
                s.time.sleep.side_effect = Waiting()
                with self.assertRaises(Waiting):
                    s.exclusive("ios", record, "watch", (expected, self.token))
                self.assertTrue(taking.is_dir())

        s.shutdown = self.shutdown
        s.inventory = devices
        s.sp = fake_driver()
        s.sp.run.side_effect = driver
        s.manual("off", "ios", record, a, "", "platform")
        self.assertEqual(calls, [a])
        self.assertFalse(taking.exists())
        self.assertEqual(s.json.loads(record.read_text())["devices"], [b])
        self.assertEqual(s.exclusive("ios", record, "watch", (expected, self.token)), 0)
        self.assertEqual(calls, [a, b])

    def test_acquire_fault(self):
        self.lock_fault("mkdir", False)

    def test_replaced_after_acquire_fault(self):
        self.lock_fault("mkdir", True)

    def test_release_fault(self):
        self.lock_fault("rmdir", False)

    def test_unlock_does_not_remove_replacement(self):
        taking = self.s.home / "android.lock.taking"
        original = Path.rmdir
        def replace(path):
            if path == taking:
                path.rename(self.s.home / "retired")
                path.mkdir()
                raise OSError("old lock retired")
            return original(path)
        with patch.object(Path, "rmdir", replace):
            self.assertEqual(self.watch(), 0)
        self.assertTrue(taking.is_dir())
        self.s.shutdown.assert_called_once()

    def test_retry_launch_write_without_repeating_shutdown(self):
        save = self.s.save
        failures = 3
        def fail_launch(path, data):
            nonlocal failures
            if path == self.record and failures:
                failures -= 1
                raise OSError("busy")
            save(path, data)
        with patch.object(self.s, "save", fail_launch):
            self.assertEqual(self.watch(), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(self.record.exists())

    def test_replacement_during_launch_write_is_never_acknowledged(self):
        save = self.s.save
        def replace(path, data):
            if path == self.record:
                other = self.s.json.loads(path.read_text())
                other["proof"]["emulator-5554"] = "replacement"
                save(path, other)
                raise OSError("changed")
            save(path, data)
        with patch.object(self.s, "save", replace):
            self.assertEqual(self.watch(), 3)
        self.s.shutdown.assert_called_once()
        data = self.s.json.loads(self.record.read_text())
        self.assertEqual(data["proof"]["emulator-5554"], "replacement")

    def test_replacement_before_expiry_is_not_owned(self):
        data = self.s.json.loads(self.record.read_text())
        data["proof"]["emulator-5554"] = "new"
        self.s.save(self.record, data)
        self.assertEqual(self.watch(), 3)
        self.s.shutdown.assert_not_called()

    def test_stalled_unlock_retries_without_another_waiter(self):
        original = Path.rmdir
        attempts = []
        def busy(path):
            if path.name == "android.lock.taking":
                attempts.append(path)
                if len(attempts) <= 3:
                    raise OSError("busy")
            return original(path)
        with patch.object(Path, "rmdir", busy):
            self.assertEqual(self.watch(), 0)
        self.assertEqual(len(attempts), 4)
        self.s.shutdown.assert_called_once()

    def test_expired_watch_retires_failed_finish_without_a_waiter(self):
        import os
        self.tick(1)
        self.initial["pid"] = os.getppid()
        self.s.save(self.holder, self.initial)
        taking = self.s.home / "android.lock.taking"
        self.s.shutdown.side_effect = [OSError("busy"), None]
        with patch.object(Path, "rmdir", side_effect=OSError("busy")), self.assertRaises(OSError):
            self.s.exclusive("android", self.record, "finish")
        self.assertTrue(taking.is_dir())
        os.utime(taking, (1, 1))
        self.now = 120
        self.s.time.sleep.side_effect = lambda _: self.fail("abandoned lock was not reclaimed")
        self.assertEqual(self.watch(), 0)
        self.assertEqual(self.s.shutdown.call_count, 2)
        self.assertFalse(taking.exists())

    def test_watch_does_not_retry_a_replacement_after_driver_failure(self):
        def replace(*args):
            if self.s.shutdown.call_count == 1:
                data = self.s.json.loads(self.record.read_text())
                data["proof"]["emulator-5554"] = "new"
                self.s.save(self.record, data)
                raise subprocess.TimeoutExpired("driver", 30)
        self.s.shutdown.side_effect = replace
        self.assertEqual(self.watch(), 3)
        self.s.shutdown.assert_called_once()
        self.assertTrue(self.record.exists())

    def test_resume_after_unlink_and_holder_write_fail_in_succession(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        def finish():
            return self.s.exclusive("android", self.record, "finish")
        with patch.object(Path, "unlink", side_effect=OSError("busy")), self.assertRaises(OSError):
            finish()
        self.assertTrue(self.record.exists())
        self.assertIn("inherited", self.s.json.loads(self.holder.read_text()))
        save = self.s.save
        def final_write(path, data):
            if path == self.holder and "inherited" not in data:
                raise OSError("read-only")
            save(path, data)
        with patch.object(self.s, "save", final_write), self.assertRaises(OSError):
            finish()
        self.assertFalse(self.record.exists())
        self.assertEqual(finish(), 0)
        self.s.shutdown.assert_called_once()

    def test_fresh_finish_retries_only_the_unreleased_device(self):
        s = self.s
        data = s.json.loads(self.record.read_text())
        data["devices"].append("emulator-5556")
        data["proof"]["emulator-5556"] = "second"
        s.save(self.record, data)
        self.tick(1)
        self.initial["pid"] = s.os.getppid()
        s.save(self.holder, self.initial)
        s.shutdown.side_effect = [OSError("busy"), None, None]
        with self.assertRaises(ValueError):
            s.exclusive("android", self.record, "finish")
        remaining = s.json.loads(self.record.read_text())
        self.assertEqual(remaining["devices"], ["emulator-5554"])
        self.assertEqual(remaining["released"], {"emulator-5556": "second"})
        self.assertEqual(s.exclusive("android", self.record, "finish"), 0)
        self.assertEqual([call.args[1] for call in s.shutdown.call_args_list],
                         ["emulator-5554", "emulator-5556", "emulator-5554"])

    def test_exit_between_driver_success_and_first_receipt_write(self):
        s = self.s
        serial = "emulator-5554"
        data = s.json.loads(self.record.read_text())
        proof = dict(boot=str(s.uuid.uuid4()), tag="b"*32, pgid=6543)
        data["proof"][serial] = proof
        s.save(self.record, data)
        self.tick(1)
        self.initial["pid"] = s.os.getppid()
        s.save(self.holder, self.initial)
        s.shutdown = self.shutdown
        driver = fake_driver()
        s.sp = driver
        driver.check_output.side_effect = [proof["boot"], proof["tag"], proof["boot"],
                                           "List of devices attached\n"]
        with patch.object(s.os, "killpg", side_effect=[None, ProcessLookupError]):
            with patch.object(s, "save", side_effect=SystemExit), self.assertRaises(SystemExit):
                s.exclusive("android", self.record, "finish")
            self.assertEqual(s.json.loads(self.record.read_text()), data)
            self.assertEqual(s.exclusive("android", self.record, "finish"), 0)
        driver.run.assert_called_once_with(["adb", "-s", serial, "emu", "kill"], timeout=15, check=True)
        self.assertFalse(self.record.exists())

    def test_first_holder_write_fails_after_shutdown(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        save = self.s.save
        failed = False
        def fail_once(path, data):
            nonlocal failed
            if path == self.holder and data.get("shutdowns") and not failed:
                failed = True
                raise OSError("first receipt write failed")
            save(path, data)
        with patch.object(self.s, "save", fail_once), self.assertRaises(OSError):
            self.s.exclusive("android", self.record, "finish")
        self.assertTrue(failed)
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 0)
        self.s.shutdown.assert_called_once()

    def test_ios_empty_list_does_not_discard_outstanding_launch(self):
        s = self.s
        key = "00000000-0000-0000-0000-000000000001"
        other = "00000000-0000-0000-0000-000000000002"
        prior = s.home / "ios.booted.test"
        receipt = s.home / "ios.pending.test"
        lock = s.home / "ios.lock"
        lock.mkdir()
        s.save(lock / "holder", dict(self.initial, pid=456))
        s.save(prior, dict(root=s.root, lease=self.lease, devices=[], proof={}))
        s.save(receipt, dict(self.initial, inherited=self.lease, launches={key: "original"}))
        s.inventory = Mock(return_value={})
        s.sp = fake_driver()
        s.check_temporary_owner = Mock()
        s.launch = Mock(return_value="new")
        next_record = s.home / "ios.booted.next"
        s.manual("boot", "ios", next_record, other, "", "platform")
        self.assertTrue(receipt.exists())
        with self.assertRaises(ValueError):
            s.manual("boot", "ios", next_record, key, "", "platform")
        s.launch.assert_called_once()

    def test_missing_file_keeps_only_outstanding_ports_reserved(self):
        self.s.android_launch = Mock(return_value="new")
        s = self.s
        receipt = self.displaced()
        self.record.unlink()
        self.holder.parent.mkdir()
        s.save(self.holder, dict(self.initial, kind="agent", pid=456, until=80, since=29))
        other = s.home / "android.booted.next"
        s.sp = fake_driver()
        with patch.object(s, "launch", return_value="new"):
            with self.assertRaises(ValueError):
                s.manual("boot", "android", self.record, "emulator-5556", "Test", "platform")
            s.manual("boot", "android", other, "emulator-5556", "Test", "platform")
            with self.assertRaises(ValueError):
                s.manual("boot", "android", other, "emulator-5554", "Test", "platform")
            self.assertTrue(receipt.exists())
            s.save(receipt, dict(self.initial, shutdowns={}))
            s.manual("boot", "android", other, "emulator-5554", "Test", "platform")

    def test_missing_port_stays_reserved_until_final_holder_receipt(self):
        self.s.android_launch = Mock(return_value="new")
        s = self.s
        key = "emulator-5554"
        receipt = self.displaced()
        data = s.json.loads(self.record.read_text())
        data.update(devices=[], proof={})
        s.save(self.record, data)
        self.holder.parent.mkdir()
        s.save(self.holder, dict(self.initial, kind="agent", pid=456, until=80, since=29))
        other = s.home / "android.booted.next"
        s.sp = fake_driver()
        with patch.object(s, "launch", return_value="new"):
            with self.assertRaises(ValueError):
                s.manual("boot", "android", other, key, "Test", "platform")
            s.save(receipt, dict(self.initial, shutdowns={}))
            s.manual("boot", "android", self.record, key, "Test", "platform")
        self.assertFalse(receipt.exists())
        self.assertEqual(s.json.loads(self.record.read_text())["proof"][key], "new")

    def test_wrong_group_cannot_discard_pending_launch(self):
        self.s.android_launch = Mock(return_value="new")
        s = self.s
        key = "emulator-5554"
        data = s.json.loads(self.record.read_text())
        data["proof"][key] = dict(boot=str(s.uuid.uuid4()), tag="b"*32, pgid=6543)
        s.save(self.record, data)
        receipt = self.displaced()
        data["proof"][key]["pgid"] = 6544
        s.save(self.record, data)
        self.holder.parent.mkdir()
        s.save(self.holder, dict(self.initial, kind="agent", pid=456, until=80, since=29))
        other = s.home / "android.booted.next"
        s.sp = fake_driver()
        s.sp.check_output.return_value = "List of devices attached\n"
        with patch.object(s.os, "killpg", side_effect=ProcessLookupError), patch.object(
                s, "launch", return_value="new"):
            s.manual("boot", "android", other, "emulator-5556", "Test", "platform")
            self.assertTrue(receipt.exists())
            with self.assertRaises(ValueError):
                s.manual("boot", "android", other, key, "Test", "platform")

    def test_device_record_cannot_self_certify_shutdown(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        data = self.s.json.loads(self.record.read_text())
        data.update(devices=[], released=data["proof"], proof={})
        self.s.save(self.record, data)
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 3)
        self.assertEqual(self.watch(), 3)
        self.assertTrue(self.record.exists())
        self.s.shutdown.assert_not_called()

    def test_empty_record_cannot_acknowledge_unreleased_devices(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        data = self.s.json.loads(self.record.read_text())
        data.update(devices=[], proof={})
        self.s.save(self.record, data)
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 3)
        self.assertEqual(self.watch(), 3)
        self.assertEqual(self.s.json.loads(self.holder.read_text()), self.initial)
        self.s.shutdown.assert_not_called()

    def test_first_waiter_after_late_exit_allows_watcher_to_wake(self):
        fragment = reservation_functions()
        script = fragment + """
HOLD_PLACE=$PWD
holder='{"root":"/old","kind":"run","until":1,"inherited":{"pid":2}}'
mkdir ios.lock
echo "$holder" >ios.lock/holder
echo '{"lease":{"pid":2}}' >"ios.booted.$(printf %s /old | cksum | cut -d ' ' -f 1)"
hold_holder() { cat "$1/holder"; }
stop_held_group() { test -f finished; }
hold_take_over ios ios.lock "$holder" && exit 1
test ! -e ios.lock/expired || exit 1
touch finished
hold_take_over ios ios.lock "$holder" && exit 1
test -f ios.lock/holder || exit 1
test ! -d ios.lock.taking || exit 1
echo 1 >ios.lock/expired
hold_take_over ios ios.lock "$holder" && test ! -d ios.lock || exit 1
test "$(cat ios.pending.*)" = "$holder"
"""
        subprocess.run(["bash", "-c", script], cwd=self.s.home, check=True)

    def test_new_finish_process_recovers_offline_android(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        save = self.s.save
        def fail_launch(path, data):
            if path == self.record:
                raise OSError("launch record busy")
            save(path, data)
        with patch.object(self.s, "save", fail_launch), self.assertRaises(OSError):
            self.s.exclusive("android", self.record, "finish")
        self.s.shutdown.side_effect = subprocess.CalledProcessError(1, "offline")
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 0)
        self.s.shutdown.assert_called_once()
        self.assertFalse(self.record.exists())
        self.assertEqual(set(self.s.json.loads(self.holder.read_text())), set(self.initial) - {"inherited", "launches"})

    def test_replacement_during_shutdown_keeps_its_record(self):
        def replace(*args):
            self.s.save(self.record, {"root": "replacement", "devices": ["emulator-5556"]})
        self.s.shutdown.side_effect = replace
        self.assertEqual(self.watch(), 3)
        self.assertEqual(self.s.json.loads(self.record.read_text())["root"], "replacement")

    def test_stopped_simulator_does_not_clear_new_launch(self):
        s = self.s
        s.shutdown = self.shutdown
        self.holder = s.home / "ios.lock/holder"
        self.holder.parent.mkdir()
        s.save(self.holder, self.initial)
        self.record = record = s.home / "ios.booted.test"
        key = "00000000-0000-0000-0000-000000000001"
        data = dict(root=s.root, checkout=["same"], lease=self.lease, devices=[key], proof={key:"old"})
        s.save(record, data)
        def probe(all_devices=False):
            s.save(record, dict(data, proof={key:"new"}))
            return {key: ("runtime", {"state":"Shutdown"})}
        s.inventory = probe
        s.sp = fake_driver()
        self.assertEqual(s.exclusive("ios", record, "watch", (s.watch_id(self.initial, self.lease, data["proof"]), self.token)), 3)
        s.sp.run.assert_not_called()
        self.assertEqual(s.json.loads(record.read_text())["proof"], {key:"new"})

    def test_git_fails_after_shutdown_then_process_restarts(self):
        self.tick(1)
        self.initial["pid"] = self.s.os.getppid()
        self.s.save(self.holder, self.initial)
        def checkout_after_shutdown(*args):
            if self.s.shutdown.called:
                raise subprocess.CalledProcessError(1, "git")
            return ["same"]
        self.s.checkout_identity.side_effect = checkout_after_shutdown
        with self.assertRaises(subprocess.CalledProcessError):
            self.s.exclusive("android", self.record, "finish")
        self.s.checkout_identity.side_effect = None
        self.s.shutdown.side_effect = subprocess.CalledProcessError(1, "offline")
        self.assertEqual(self.s.exclusive("android", self.record, "finish"), 0)
        self.s.shutdown.assert_called_once()

    def test_release_result(self):
        source = (LIB / "e2e-gate.sh").read_text()
        start = source.index("release_platform() {")
        fragment = source[start:source.index("\n}", start)+2]
        script = fragment + """
HELD=android IOS_RUN="" RUN_TICKET="" RENEWER="" calls=0
hold_release() { calls=$((calls+1)); [ "$calls" -ge 2 ]; }
if release_platform; then exit 1; fi
[ "$HELD" = android ] && release_platform && [ -z "$HELD" ] && [ "$calls" = 2 ]
"""
        subprocess.run(["bash", "-c", script], cwd=self.s.home, check=True)


if __name__ == "__main__":
    unittest.main()
