"""Only a private, simulated iOS registry is used here."""
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
import shutil
import subprocess as sp
import sys
import tempfile
import time
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'templates/review/lib/simulators.py'
DEVICE = '01234567-aaaa-bbbb-cccc-abcdef012345'
MODEL = 'com.apple.CoreSimulator.SimDeviceType.iPhone-15'
RUNTIME = 'com.apple.CoreSimulator.SimRuntime.iOS-18-0'

DRIVER = """#!/usr/bin/env python3
import json
import os
import sys
import time
from pathlib import Path
p = Path('state')
data = json.loads(p.read_text())
if sys.argv[2] == 'list':
    if Path('change').exists():
        change = Path('change').read_text()
        if change == 'holder':
            holder = Path('registry/ios.lock/holder')
            holder.write_text(json.dumps(dict(json.loads(holder.read_text()), session='other')))
        if change == 'creator':
            record = Path('registry/ios.created.test')
            info = json.loads(record.read_text())
            info['creators'][data['udid']]['session'] = 'other'
            record.write_text(json.dumps(info))
    if data['state'] == 'Booting':
        if Path('observed').exists():
            data['state'] = 'Booted'
            p.write_text(json.dumps(data))
        Path('observed').touch()
    if Path('list-fault').exists() and data['state'] == 'Booted':
        Path('list-fault').unlink()
        sys.exit(1)
    if Path('cancel').exists() and Path('listed').exists():
        Path('request').unlink(missing_ok=True)
    Path('listed').touch()
    devices = [data]
    if Path('outside').exists() and Path('second-list').exists():
        devices.append(dict(data, udid='outside', state='Booted', isAvailable=False))
    Path('second-list').touch()
    if Path('peer').is_symlink():
        devices.append(json.loads(Path('peer').read_text()))
    print(json.dumps({'devices': {data['runtime']: devices}}))
elif Path('peer').is_symlink() and sys.argv[3] != data['udid']:
    sys.exit('wrong simulator')
elif sys.argv[2] == 'getenv':
    if Path('replace-checkout').exists():
        Path('.git').rename('.git-old')
        Path('.git').mkdir()
        Path('replace-checkout').unlink()
    if Path('replace-entry').exists():
        registry = Path('registry/simulators.json')
        entries = json.loads(registry.read_text())
        entries[data['udid']]['session'] = 'another'
        registry.write_text(json.dumps(entries))
    if Path('transfer').exists():
        holder = Path('registry/ios.lock/holder')
        previous = json.loads(holder.read_text())
        holder.write_text(json.dumps(dict(previous, **{('token' if 'token' in previous else 'session'): 'replacement'})))
    if data['state'] == 'Booting':
        Path('premature').touch()
        sys.exit(1)
    if Path('fault').exists():
        Path('fault').unlink()
        sys.exit(1)
    if not data.get('tag'):
        sys.exit(1)
    print(data['tag'])
elif sys.argv[2] == 'create':
    data.update(name=sys.argv[3], state='Booted', tag='peer', lastBootedAt='2025-03-01T10:00:01Z')
    p.write_text(json.dumps(data))
    print(data['udid'])
elif sys.argv[2] == 'boot':
    assert data['state'] == 'Shutdown'
    state = 'Booting' if Path('slow').exists() else 'Booted'
    data.update(state=state, lastBootedAt='2025-03-01T10:00:00Z', tag=os.getenv('SIMCTL_CHILD_REVIEW_BOOT_ID', ''))
    p.write_text(json.dumps(data))
    Path('started').touch()
    if Path('boot-fault').exists():
        sys.exit(1)
    for _ in range(500):
        if Path('continue').exists():
            break
        time.sleep(.01)
    else:
        sys.exit(2)
elif sys.argv[2] == 'delete':
    Path('deleted').touch()
elif sys.argv[2] == 'shutdown':
    Path('stopped').write_text(data['lastBootedAt'])
    data.update(state='Shutdown')
    p.write_text(json.dumps(data))
else:
    sys.exit(3)
"""


class ReservationRollback(unittest.TestCase):
    def test_only_new_acquisitions_are_rolled_back(self):
        for release in (False, True):
            with self.subTest(release=release), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp).resolve()
                sp.run(['git', 'init', '-q'], cwd=root, check=True, timeout=30)
                (root / '.review').mkdir()
                (root / '.review/land.conf').write_text('E2E_WAIT=1\n')
                locks = root / 'devices'
                lib = root / 'lib'
                shutil.copytree(SCRIPT.parent, lib)
                with (lib / 'common.sh').open('a') as source:
                    source.write("""
eval "$(declare -f hold_extend | sed '1s/hold_extend/real_extend/')"
hold_extend() {
    if [ "$RELEASE_FIRST" = yes ]; then
        mv "$1" "$HOLD_PLACE/released" || exit 5
    fi
    real_extend "$@"
}
""")
                def take(*platforms):
                    return sp.run(['bash', lib / 'device.sh', 'take', *platforms],
                                  cwd=root, capture_output=True, timeout=90, text=True,
                                  env=dict(os.environ, DEVICE_LOCK_DIR=str(locks),
                                           RELEASE_FIRST='yes' if release else 'no'))

                first = take('android')
                self.assertEqual(first.returncode, 0, first.stderr)
                android = locks / 'android.lock'
                ios = locks / 'ios.lock'
                ios.mkdir()
                peer = json.loads((android / 'holder').read_text())
                peer.update(root='/other', pid=1, pid_started='', session='peer',
                            checkout=['/other/.git', 1, 2])
                (ios / 'holder').write_text(json.dumps(peer))
                both = take('android', 'ios')
                self.assertEqual(both.returncode, 75, both.stderr)
                self.assertIn('android: held', both.stdout + both.stderr)
                self.assertEqual((locks / 'released').exists(), release)
                self.assertEqual(android.exists(), not release)
                self.assertEqual(json.loads((ios / 'holder').read_text()), peer)


class SlotSetup(unittest.TestCase):
    def test_legacy_update_preserves_revoked_grants(self):
        import runpy
        installer = SCRIPT.with_name('permissions.py')
        rules = runpy.run_path(str(installer))
        push = 'Bash(git push:*)'
        devices = {rule for rule in rules['GRANTS'] if rule.endswith('/device.sh:*)')}
        self.assertIn(push, rules['GRANTS'])
        self.assertEqual(len(devices), 2)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            env = dict(PATH=os.environ['PATH'], HOME=tmp, GIT_CONFIG_NOSYSTEM='1')
            settings = root / '.claude/settings.json'
            settings.parent.mkdir()
            (root / '.review').mkdir()
            (root / '.review/land.conf').write_text('LANDING=merge\n')
            settings.write_text(json.dumps({
                'hooks': {'PreToolUse': [rules['OLD_HOOK']]},
                'permissions': {'allow': sorted(set(rules['GRANTS']) - devices - {push})}}))
            for args in (['init', '-q'], ['add', '.claude/settings.json'],
                         ['-c', 'user.name=Test', '-c', 'user.email=test@example.invalid',
                          'commit', '-qm', 'previous profile']):
                sp.run(['git', *args], cwd=root, env=env, check=True)
            result = sp.run([sys.executable, '-B', installer, '--install'], cwd=root,
                            env=env, capture_output=True, text=True)
            migrated = json.loads(settings.read_text())
            allowed = migrated['permissions']['allow']
            self.assertIn(rules['HOOK'], migrated['hooks']['PreToolUse'], result.stderr)
            self.assertTrue(devices.issubset(allowed))
            self.assertNotIn(push, allowed)
            self.assertEqual(result.returncode, 3, result.stdout)

            update = (SCRIPT.parents[3] / "update.sh").read_text()
            start = update.index("check_delivery_permissions() {")
            check = update[start:update.index("\n}", start)+2] + """
uses_claude_delivery() { return 0; }
landing_level() { echo merge; }
die() { echo "$*" >&2; exit 1; }
LIB_DIR=$1
check_delivery_permissions
"""
            def apply_update():
                return sp.run(["bash", "-c", check, "test", SCRIPT.parent], cwd=root,
                              env=env, capture_output=True, text=True, timeout=15)

            # Start the ordinary update from the original profile, without
            # relying on any rule that --install just wrote into the copy.
            sp.run(["git", "restore", "--worktree", ".claude/settings.json"],
                   cwd=root, env=env, check=True)
            for _ in range(2):
                updated = apply_update()
                self.assertEqual(updated.returncode, 0, updated.stderr)
                self.assertIn("restricted", updated.stdout)
                kept = json.loads(settings.read_text())["permissions"]["allow"]
                self.assertNotIn(push, kept)
                self.assertTrue(devices.issubset(kept))
            self.assertEqual(sp.run([sys.executable, "-B", installer], cwd=root,
                                    env=env, capture_output=True).returncode, 3)
            # A missing grant and a disabled guard are different problems.
            local = settings.with_name("settings.local.json")
            local.write_text(json.dumps({"disableAllHooks": True}))
            self.assertNotEqual(apply_update().returncode, 0)

    def test_ios_example_uses_only_assigned_id(self):
        template = (SCRIPT.parent.parent / 'project/e2e.sh').read_text()
        body = template.split('#     ios)\n', 1)[1].split('#       status=$?', 1)[0]
        harness = '\n'.join(line[2:] for line in body.splitlines())
        devices = [{'name': '{App} Tests', 'udid': key} for key in ('one', 'two')]
        stubs = """xcrun() { echo "$DEVICES"; }
xcodebuild() { while [ "$1" != -destination ]; do shift || exit 1; done; echo "$2"; }
"""
        tools = tempfile.TemporaryDirectory()
        self.addCleanup(tools.cleanup)
        Path(tools.name, 'jq').symlink_to(shutil.which('jq'))
        for key in ('one', 'two', 'missing', ''):
            with self.subTest(key=key):
                env = dict(PATH=tools.name, REPORTS='reports',
                           DEVICES=json.dumps({'devices': {'runtime': devices}}), E2E_IOS_UDID=key)
                run = sp.run(['/bin/bash', '-uc', stubs + harness], env=env, text=True, capture_output=True)
                self.assertEqual(run.returncode, 75 if key in ('missing', '') else 0, run.stderr)
                self.assertEqual(run.stdout.strip(), '' if key in ('missing', '') else f'id={key}')

    def test_only_unconfigured_ios_project_gets_upgrade_steps(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            sp.run(['git', 'init', '-q'], cwd=root, check=True)
            conf = root / 'land.conf'

            def hint(settings):
                conf.write_text(settings)
                result = sp.check_output(['bash', '-uc', '. "$1"; ios_setup_hint land.conf',
                                          'setup', SCRIPT.parent / 'common.sh'], cwd=root, text=True)
                self.assertEqual(conf.read_text(), settings)
                return result

            self.assertEqual(hint(''), '')
            (root / 'app.pbxproj').write_text('SDKROOT = iphoneos; com.apple.product-type.application')
            self.assertIn('E2E_IOS_UDID', hint(''))
            self.assertEqual(hint('E2E_LOCK=off'), '')
            partial = f'E2E_IOS_TARGETED=yes\nE2E_IOS_MODEL={MODEL}\n'
            self.assertIn('E2E_IOS_RUNTIME', hint(partial))
            self.assertEqual(hint(partial + f'E2E_IOS_RUNTIME={RUNTIME}'), '')


class SimulatorOwnership(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = root = Path(tmp.name).resolve()
        self.home = root / 'registry'
        self.home.mkdir(mode=0o700)
        self.registry = self.home / 'simulators.json'
        self.env = dict(os.environ, PATH=str(root) + os.pathsep + os.environ['PATH'],
                        CODEX_THREAD_ID='synthetic', REVIEW_RUN_LEASE='')
        for key in ('GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_COMMON_DIR'):
            self.env.pop(key, None)
        sp.run(['git', 'init', '-q'], cwd=root, env=self.env, check=True)
        driver = root / 'xcrun'
        driver.write_text(DRIVER)
        driver.chmod(0o700)
        device = dict(udid=DEVICE, name='QA', deviceTypeIdentifier=MODEL, runtime=RUNTIME,
                      state='Shutdown', isAvailable=True)
        (root / 'state').write_text(json.dumps(device))
        entry = dict(project=str(root / '.git'), model=MODEL, runtime=RUNTIME, name='QA')
        self.registry.write_text(json.dumps({DEVICE: entry}))
        self.watcher = (self.home / 'watcher').open('a')
        self.addCleanup(self.watcher.close)
        fcntl.flock(self.watcher, fcntl.LOCK_EX)

    def test_auto_requires_a_verified_driver_and_honours_exclusive_mode(self):
        conf = self.root / "land.conf"
        driver = self.root / "e2e.sh"
        def enabled(settings):
            conf.write_text(settings)
            result = sp.run(["bash", "-uc", '. "$1"; ios_targeted land.conf', "test",
                             SCRIPT.parent / "common.sh"], cwd=self.root, env=self.env)
            self.assertIn(result.returncode, (0, 1))
            return result.returncode == 0
        driver.write_text('# example E2E_IOS_UDID: any-iphone\necho "$E2E_IOS_UDID"\n')
        self.assertFalse(enabled(""))
        driver.write_text("# E2E_IOS_UDID: any-iphone\n")
        self.assertTrue(enabled(""))
        self.assertFalse(enabled("E2E_IOS_TARGETED=no"))
        self.assertFalse(enabled("E2E_IOS_TARGETED=yes"))
        self.assertFalse(enabled("E2E_IOS_MODEL=partial"))

    def test_auto_never_selects_an_unavailable_or_non_phone_device(self):
        for changed in (dict(isAvailable=False), dict(deviceTypeIdentifier=MODEL.replace("iPhone", "iPad"))):
            data = json.loads((self.root / "state").read_text())
            data.update(isAvailable=True, deviceTypeIdentifier=MODEL)
            data.update(changed)
            (self.root / "state").write_text(json.dumps(data))
            result = sp.run([sys.executable, "-B", SCRIPT, self.home, "iphone-target"],
                            cwd=self.root, env=self.env, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 75, result.stderr)
            self.assertFalse(result.stdout.strip())

    def test_default_settings_with_two_compatible_harnesses(self):
        self.run_pair(automatic=True)

    def test_two_worktrees_run_ios_gates_together(self):
        self.run_pair(automatic=False)

    def paired_worktrees(self, automatic=False):
        env = dict(self.env, HOME=str(self.root), DEVICE_LOCK_DIR=str(self.home),
                   REVIEW_IOS_SLOTS='2', E2E_AGAIN='true', E2E_REPEAT_PAUSE='0', GIT_CONFIG_NOSYSTEM='1')
        review = self.root / '.review'
        review.mkdir()
        (self.root / 'app.pbxproj').write_text('SDKROOT = iphoneos; com.apple.product-type.application')
        (review / 'land.conf').write_text(
            f'E2E_LOCK=platform\nE2E_IOS_TARGETED=yes\nE2E_IOS_MODEL={MODEL}\n'
            f'E2E_IOS_RUNTIME={RUNTIME}\nE2E_WAIT=10\n')
        harness = review / 'e2e.sh'
        harness.write_text("""#!/bin/sh
set -eu
echo "$E2E_IOS_UDID" > assigned
for i in $(seq 1 450); do
  if [ -f "$HOME/done" ]; then
    echo '<testsuite><testcase classname="App" name="check"/></testsuite>' > "$2/test.xml"
    exit 0
  fi
  sleep .1
done
exit 1
""")
        if automatic:
            (review / 'land.conf').write_text((SCRIPT.parent.parent / 'project/land.conf').read_text())
            harness.write_text(harness.read_text().replace(
                'set -eu', '# E2E_IOS_UDID: any-iphone\nset -eu'))
        harness.chmod(0o700)

        def git(*args):
            sp.run(['git', *args], cwd=self.root, env=env, check=True)

        (self.root / '.gitignore').write_text('/*\n!/.review/\n/.review/runs/\n!/app.pbxproj\n!/.gitignore\n')
        git('add', '.gitignore', '.review', 'app.pbxproj')
        git('-c', 'user.name=Test', '-c', 'user.email=test@example.invalid', 'commit', '-qm', 'fixture')
        other = self.root / 'second'
        git('worktree', 'add', '-q', '--detach', str(other))
        second = '11234567-aaaa-bbbb-cccc-abcdef012345'
        entry = json.loads(self.registry.read_text())[DEVICE]
        self.registry.write_text(json.dumps({DEVICE: entry, second: dict(entry, name='Second')}))
        device = json.loads((self.root / 'state').read_text())
        (other / 'state').write_text(json.dumps(dict(device, udid=second, name='Second')))
        (other / 'peer').symlink_to(self.root / 'state')
        (self.root / 'peer').symlink_to(other / 'state')
        return env, other, second

    def test_release_while_peer_keeps_its_slot(self):
        env, other, second = self.paired_worktrees()

        def device(folder, *args):
            result = sp.run([SCRIPT.with_name('device.sh'), *args], cwd=folder, timeout=10,
                            env=dict(env, CODEX_THREAD_ID=folder.name), capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            return result.stdout.strip()

        for folder, key in ((self.root, DEVICE), (other, second)):
            (folder / 'continue').touch()
            self.assertEqual(device(folder, 'take', 'ios', '--simulator', MODEL, RUNTIME), key)
        peer = json.loads(self.registry.read_text())[second]
        device(self.root, 'release', 'ios')
        self.assertTrue((self.root / 'stopped').exists())
        self.assertFalse((other / 'stopped').exists())
        entries = json.loads(self.registry.read_text())
        self.assertNotIn('owner', entries[DEVICE])
        self.assertEqual(entries[second], peer)
        device(other, 'release', 'ios')
        self.assertTrue((other / 'stopped').exists())

    def run_pair(self, automatic):
        env, other, second = self.paired_worktrees(automatic)
        processes = []
        try:
            for root, key in ((self.root, DEVICE), (other, second)):
                (root / 'continue').touch()
                with (root / 'gate.log').open('w') as log:
                    process = sp.Popen([SCRIPT.parent / 'e2e-gate.sh', 'run', '.review/runs/device', 'T-102'],
                                       env=dict(env, CODEX_THREAD_ID=key), cwd=root,
                                       stdout=log, stderr=sp.STDOUT, text=True)
                processes.append(process)
                for _ in range(600):
                    if process.poll() is not None:
                        self.fail((root / 'gate.log').read_text()[-800:])
                    if (root / 'assigned').exists() and (root / 'assigned').stat().st_size:
                        break
                    time.sleep(.05)
                self.assertTrue((root / 'assigned').exists(), (root / 'gate.log').read_text()[-800:])
                self.assertEqual((root / 'assigned').read_text().strip(), key)
            self.assertTrue(all(p.poll() is None for p in processes))
            if automatic:
                # The harness is still alive past its original launch window.
                entries = json.loads(self.registry.read_text())
                for entry in entries.values():
                    if entry.get("run"):
                        entry["until"] = 1
                self.registry.write_text(json.dumps(entries))
            self.assertFalse((self.root / 'stopped').exists())
        finally:
            (self.root / 'done').touch()
            for process in processes:
                process.wait(timeout=40)
        for root, process in zip((self.root, other), processes):
            self.assertEqual(process.returncode, 0, (root / 'gate.log').read_text()[-800:])
            self.assertEqual((root / 'stopped').read_text(), '2025-03-01T10:00:00Z')

    def invoke(self, *args):
        return sp.Popen([sys.executable, '-B', SCRIPT, self.home, *args], cwd=self.root, env=self.env,
                        stdout=sp.DEVNULL, stderr=sp.PIPE, text=True)

    def take(self, interrupt, replace=False, wrapper=False):
        if wrapper:
            # Simulate the shell disappearing while its Python child continues.
            script = 'import subprocess, sys; sys.exit(subprocess.call(sys.argv[1:]))'
            process = sp.Popen([sys.executable, '-c', script, sys.executable, '-B', SCRIPT,
                                self.home, 'take', MODEL, RUNTIME, '1'], cwd=self.root,
                               env=self.env, stdout=sp.DEVNULL, stderr=sp.PIPE, text=True)
        else:
            process = self.invoke('take', MODEL, RUNTIME, '1')
        try:
            for _ in range(500):
                if (self.root / 'started').exists() or process.poll() is not None:
                    break
                time.sleep(.01)
            self.assertTrue((self.root / 'started').exists(), process.poll())
            if interrupt:
                process.send_signal(interrupt)
                self.assertEqual(process.wait(3), -interrupt)
        finally:
            if replace:
                path = self.root / 'state'
                path.write_text(json.dumps(dict(json.loads(path.read_text()), tag='peer')))
            (self.root / 'continue').touch()
            _, err = process.communicate(timeout=10)
        if not interrupt:
            self.assertEqual(process.returncode, 0, err)
        # The detached worker inherits stderr. communicate waits for its exit.
        return json.loads(self.registry.read_text())[DEVICE]

    def reclaim(self):
        self.watcher.close()
        proc = self.invoke('watch')
        _, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 3, err)
        self.assertNotIn('owner', json.loads(self.registry.read_text())[DEVICE])

    def test_shell_interruption(self):
        entry = self.take(signal.SIGKILL, wrapper=True)
        self.assertEqual(entry['until'], 0)
        self.reclaim()
        self.assertEqual((self.root / 'stopped').read_text(), '2025-03-01T10:00:00Z')

    def test_interruption(self):
        entry = self.take(signal.SIGKILL)
        self.assertEqual(entry['starting'], json.loads((self.root / 'state').read_text())['tag'])
        self.assertLessEqual(entry['until'], time.time())
        self.reclaim()
        self.assertEqual((self.root / 'stopped').read_text(), '2025-03-01T10:00:00Z')

    def test_replacement(self):
        self.take(signal.SIGTERM)
        path = self.root / 'state'
        path.write_text(json.dumps(dict(json.loads(path.read_text()), lastBootedAt='2025-03-01T10:00:01Z')))
        self.reclaim()
        self.assertFalse((self.root / 'stopped').exists())

    def test_replaced_before_receipt(self):
        entry = self.take(signal.SIGKILL, replace=True)
        self.assertNotIn('boot', entry)
        self.reclaim()
        self.assertFalse((self.root / 'stopped').exists())

    def test_cancel_before_boot(self):
        root = self.root
        git = root / '.git'
        request = root / 'request'
        checkout = [str(git), git.stat().st_dev, git.stat().st_ino,
                    root.stat().st_dev, root.stat().st_ino]
        request.write_text(json.dumps(dict(root=str(root), checkout=checkout)))
        (root / 'cancel').touch()
        (root / 'continue').touch()
        proc = self.invoke('take', MODEL, RUNTIME, '1', '0', str(request))
        _, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 143, err)
        self.assertFalse((root / 'started').exists())
        self.assertNotIn('owner', json.loads(self.registry.read_text())[DEVICE])

    def test_release_before_watcher(self):
        self.take(signal.SIGKILL)
        proc = self.invoke('release')
        _, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 0, err)
        self.assertEqual((self.root / 'stopped').read_text(), '2025-03-01T10:00:00Z')

    def test_unmarked_restart(self):
        self.take(None)
        path = self.root / 'state'
        path.write_text(json.dumps(dict(json.loads(path.read_text()), tag='')))
        proc = self.invoke('release')
        _, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 1, err)
        self.assertFalse((self.root / 'stopped').exists())
        entry = json.loads(self.registry.read_text())[DEVICE]
        self.assertIn('owner', entry)
        self.assertIn('error', entry)

    def failed_launch(self, fault):
        (self.root / fault).touch()
        (self.root / 'continue').touch()
        proc = self.invoke('take', MODEL, RUNTIME, '1')
        _, err = proc.communicate(timeout=10)
        self.assertNotEqual(proc.returncode, 0, err)
        self.reclaim()
        self.assertEqual((self.root / 'stopped').read_text(), '2025-03-01T10:00:00Z')

    def test_boot_error_after_start(self):
        self.failed_launch('boot-fault')

    def test_inventory_error_after_start(self):
        self.failed_launch('list-fault')

    def test_read_failure(self):
        (self.root / 'fault').touch()
        (self.root / 'continue').touch()
        proc = self.invoke('take', MODEL, RUNTIME, '1')
        _, err = proc.communicate(timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertIn('getenv', err)
        self.reclaim()
        self.assertEqual((self.root / 'stopped').read_text(), '2025-03-01T10:00:00Z')

    def dispatch_twice(self, action, expected):
        (self.root / 'continue').touch()
        harness = self.root / 'harness'
        harness.write_text('#!/bin/sh\necho "$E2E_IOS_UDID" >> calls\nexit 75\n')
        harness.chmod(0o700)
        gate = (SCRIPT.parent / 'e2e-gate.sh').read_text()
        start = gate.index('call_harness() {')
        function = gate[start:gate.index('\n}', start) + 2]
        script = function + """
set -u
LIB_DIR=$1 HOLD_PLACE=$2 RUN_DIR=$PWD PROJECT_ROOT=$PWD
platform=ios HARNESS=$PWD/harness E2E_CHOSEN=false E2E_TIMEOUT=0 HELD=""
mkdir -p e2e/ios
IOS_RUN=$HOLD_PLACE/ios.run.synthetic
exec 9<>"$IOS_RUN"
python3 -c 'import fcntl, os; fcntl.flock(9, fcntl.LOCK_EX); os.lseek(9, 123, 0)' || exit 1
REVIEW_RUN_LEASE=ios.run.synthetic python3 -B "$LIB_DIR/simulators.py" "$HOLD_PLACE" \
    take "$3" "$4" 1 > "$IOS_RUN" || exit 1
IOS_UDID=$(cat "$IOS_RUN")
call_harness ios e2e/ios
test "$exit_code" = 75 || exit 1
if [ "$5" = expire ]; then
    python3 -c 'import json, pathlib
p = pathlib.Path("registry/ios.lock/holder")
p.write_text(json.dumps(dict(json.loads(p.read_text()), until=0)))'
elif [ "$5" = long ]; then
    python3 -c 'import json, pathlib
p = pathlib.Path("registry/simulators.json")
entries = json.loads(p.read_text())
for entry in entries.values():
    if entry.get("run"):
        entry["until"] = 1
p.write_text(json.dumps(entries))'
elif [ "$5" = restart ]; then
    python3 -c 'import json, pathlib
p = pathlib.Path("state")
p.write_text(json.dumps(dict(json.loads(p.read_text()), tag="peer")))'
fi
call_harness ios e2e/ios
test "$exit_code" = 75
"""
        result = sp.run(['bash', '-c', script, 'test', SCRIPT.parent, self.home, MODEL, RUNTIME, action],
                        cwd=self.root, env=self.env, capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual((self.root / 'calls').read_text().splitlines(), [DEVICE] * expected)
        self.assertFalse((self.root / 'stopped').exists())

    def test_watcher_waits_for_harness_group_without_descriptor(self):
        (self.root / 'continue').touch()
        script = """
exec 9<>"$2/ios.run.group"
python3 -c 'import fcntl, os; fcntl.flock(9, fcntl.LOCK_EX); os.lseek(9, 123, 0)' || exit 1
REVIEW_RUN_LEASE=ios.run.group python3 -B "$1" "$2" take "$3" "$4" 1 || exit 1
python3 -B "$1" "$2" verify-run "$5" ios.run.group || exit 1
exec 9>&-
touch cleaning
for i in {1..250}; do test -e finish && exit 0; sleep 0.1; done
exit 1
"""
        worker = sp.Popen(['bash', '-c', script, 'test', SCRIPT, self.home, MODEL, RUNTIME, DEVICE],
                          cwd=self.root, env=self.env, start_new_session=True, stdout=sp.DEVNULL)
        try:
            for _ in range(150):
                if (self.root / 'cleaning').exists() or worker.poll() is not None:
                    break
                time.sleep(.05)
            self.assertTrue((self.root / 'cleaning').exists())
            self.watcher.close()
            watcher = self.invoke('watch')
            try:
                with self.assertRaises(sp.TimeoutExpired):
                    watcher.wait(timeout=2)
                self.assertFalse((self.root / 'stopped').exists())
            finally:
                (self.root / 'finish').touch()
                worker.wait(timeout=4)
                _, err = watcher.communicate(timeout=10)
            self.assertEqual(watcher.returncode, 3, err)
            self.assertEqual((self.root / 'stopped').read_text(), 'ours')
        finally:
            (self.root / 'finish').touch()
            worker.wait(timeout=4)

    def test_cancel_during_harness_cleanup_keeps_marker_for_watcher(self):
        gate = (SCRIPT.parent / 'e2e-gate.sh').read_text()
        body = gate[gate.index('release_platform() {'):gate.index("trap 'stop_gate 143'")]
        script = body + r"""
IOS_RUN=$PWD/marker IOS_UDID=test HELD="" RENEWER="" LIB_DIR=$PWD HOLD_PLACE=$PWD
exec 9<> "$IOS_RUN"
python3() { touch released; }
set -m
( trap 'sleep 0.4; exit' TERM; touch ready; sleep 2 ) &
HARNESS_PID=$!
set +m
for i in {1..100}; do test -e ready && break; sleep 0.01; done
test -e ready || exit 1
trap 'release_platform' EXIT
stop_gate 143
"""
        result = sp.run(['bash', '-c', script], cwd=self.root, timeout=6, capture_output=True)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertFalse((self.root / 'released').exists())
        self.assertTrue((self.root / 'marker').exists())

    def test_restart_between_attempts(self):
        self.dispatch_twice('restart', 1)

    def test_live_harness_can_retry_past_the_launch_window(self):
        self.dispatch_twice('long', 2)
        self.reclaim()
        self.assertFalse((self.home / 'ios.run.synthetic').exists())

    def test_expired_holder_cannot_retry(self):
        self.dispatch_twice('expire', 1)

    def test_unchanged_launch_allows_retry(self):
        self.dispatch_twice('unchanged', 2)

    def test_booting_with_timestamp_is_not_ready(self):
        (self.root / 'slow').touch()
        entry = self.take(None)
        self.assertTrue((self.root / 'observed').exists())
        self.assertFalse((self.root / 'premature').exists())
        self.assertEqual(entry['boot'][-1], '2025-03-01T10:00:00Z')

    def test_release_cancels_both_kinds_of_ios_request(self):
        owner = self.take(None)
        env = dict(self.env, CODEX_THREAD_ID='waiting-peer', DEVICE_LOCK_DIR=str(self.home))
        device = SCRIPT.with_name('device.sh')
        waiters = []
        try:
            for args in ([], ['--simulator', MODEL, RUNTIME]):
                waiter = sp.Popen([device, 'take', 'ios', *args], cwd=self.root, env=env,
                                  stdout=sp.DEVNULL, stderr=sp.DEVNULL)
                waiters.append(waiter)
                pattern = f'ios.waiting.*.{waiter.pid}'
                for _ in range(500):
                    if any(self.home.glob(pattern)) or waiter.poll() is not None:
                        break
                    time.sleep(.01)
                self.assertTrue(any(self.home.glob(pattern)))
            release = sp.run([device, 'release', 'ios'], cwd=self.root, env=env,
                             capture_output=True, text=True, timeout=20)
            self.assertEqual(release.returncode, 0, release.stderr)
            self.assertFalse(list(self.home.glob('ios.waiting.*')))
            for waiter in waiters:
                self.assertNotEqual(waiter.wait(5), 0)
            self.assertEqual(json.loads(self.registry.read_text())[DEVICE], owner)
            self.assertFalse((self.root / 'stopped').exists())
        finally:
            for waiter in waiters:
                if waiter.poll() is None:
                    waiter.terminate()
                    waiter.wait(5)

    def test_temporary_delete_checks_owner_after_discovery(self):
        self.registry.write_text('{}')
        lock = self.home / 'ios.lock'
        lock.mkdir()
        git = self.root / '.git'
        owner = dict(root=str(self.root), checkout=[str(git), git.stat().st_dev, git.stat().st_ino])
        session = json.loads(sp.check_output([sys.executable, SCRIPT, self.home, 'manual-owner'],
                                             cwd=self.root, env=self.env))['session']
        holder = dict(**owner, session=session, kind='agent', until=time.time() + 120)
        record = self.home / 'ios.created.test'
        name = 'Review-' + 'a' * 32
        path = self.root / 'state'
        path.write_text(json.dumps(dict(json.loads(path.read_text()), name=name)))
        for change in ('holder', 'creator', 'valid'):
            with self.subTest(change=change):
                (lock / 'holder').write_text(json.dumps(holder))
                record.write_text(json.dumps(dict(**owner, creations={DEVICE: name},
                                                  creators={DEVICE: dict(session=session)})))
                (self.root / 'change').write_text(change)
                (self.root / 'deleted').unlink(missing_ok=True)
                proc = self.invoke('manual', 'delete', 'ios', str(record), '', '', 'platform')
                _, err = proc.communicate(timeout=10)
                self.assertEqual((self.root / 'deleted').exists(), change == 'valid', err)
                self.assertEqual(proc.returncode == 0, change == 'valid', err)
                self.assertEqual(record.exists(), change != 'valid')

    def test_exclusive_waiter_can_withdraw_beside_targeted_peer(self):
        owner = self.take(None)
        env = dict(self.env, CODEX_THREAD_ID='waiting-peer', DEVICE_LOCK_DIR=str(self.home))
        device = SCRIPT.with_name('device.sh')
        with sp.Popen([device, 'take', 'ios'], cwd=self.root, env=env,
                      stdout=sp.DEVNULL, stderr=sp.PIPE, text=True) as waiter:
            try:
                for _ in range(500):
                    if any(self.home.glob(f'ios.waiting.*.{waiter.pid}')) or waiter.poll() is not None:
                        break
                    time.sleep(.01)
                self.assertTrue(any(self.home.glob(f'ios.waiting.*.{waiter.pid}')))
                with sp.Popen([device, 'release', 'ios'], cwd=self.root, env=env,
                              stdout=sp.PIPE, stderr=sp.STDOUT, text=True) as release:
                    for _ in range(500):
                        if release.poll() is not None or waiter.poll() is not None:
                            break
                        time.sleep(.01)
                    log, _ = release.communicate(timeout=10)
                    self.assertEqual(release.returncode, 0, log)
                self.assertNotEqual(waiter.wait(5), 0)
                self.assertFalse(any(self.home.glob('ios.waiting.*')))
                self.assertEqual(json.loads(self.registry.read_text())[DEVICE], owner)
                self.assertFalse((self.root / 'stopped').exists())
            finally:
                if waiter.poll() is None:
                    waiter.terminate()

    def test_expired_platform_cannot_stop_a_device_or_block_new_work(self):
        self.take(None)
        path = self.home / 'ios.lock/holder'
        old = json.loads(path.read_text())
        path.write_text(json.dumps(dict(old, until=1)))
        proc = self.invoke('release')
        _, err = proc.communicate(timeout=10)
        self.assertNotEqual(proc.returncode, 0, err)
        self.assertFalse((self.root / 'stopped').exists())
        self.assertEqual(json.loads(path.read_text())['until'], 1)
        # After the old launch ends independently, a fresh request can use the slot.
        device = self.root / 'state'
        device.write_text(json.dumps(dict(json.loads(device.read_text()), state='Shutdown')))
        self.assertNotEqual(self.take(None)['gate_token'], old['token'])

    def manual_interruption(self, replacement=False, wrapper=False):
        record = self.home / 'ios.booted.test'
        if wrapper:
            (self.root / '.review').mkdir()
            (self.root / '.review/land.conf').write_text('E2E_LOCK=off\n')
            proc = sp.Popen([SCRIPT.with_name('device.sh'), 'boot', 'ios', DEVICE],
                            cwd=self.root, env=dict(self.env, DEVICE_LOCK_DIR=str(self.home)),
                            stdout=sp.DEVNULL, stderr=sp.PIPE, text=True)
        else:
            proc = self.invoke('manual', 'boot', 'ios', str(record), DEVICE, '', 'off')
        try:
            for _ in range(500):
                if (self.root / 'started').exists() or proc.poll() is not None:
                    break
                time.sleep(.01)
            self.assertTrue((self.root / 'started').exists())
            proc.kill()
            self.assertEqual(proc.wait(3), -signal.SIGKILL)
            if replacement:
                path = self.root / 'state'
                path.write_text(json.dumps(dict(json.loads(path.read_text()), tag='peer')))
        finally:
            (self.root / 'continue').touch()
            proc.communicate(timeout=10)
        self.assertFalse((self.home / 'ios.lock.taking').exists())
        self.assertEqual((self.root / 'stopped').exists(), not replacement)
        self.assertFalse(any(self.home.glob('ios.booted.*')))

    def test_manual_shell_interruption(self):
        self.manual_interruption(wrapper=True)

    def test_manual_interruption(self):
        self.manual_interruption()

    def test_manual_replacement(self):
        self.manual_interruption(replacement=True)

    def test_manual_failed_command_after_boot(self):
        record = self.home / 'ios.booted.test'
        (self.root / 'boot-fault').touch()
        proc = self.invoke('manual', 'boot', 'ios', str(record), DEVICE, '', 'off')
        proc.communicate(timeout=10)
        self.assertNotEqual(proc.returncode, 0)
        self.assertEqual((self.root / 'stopped').read_text(), '2025-03-01T10:00:00Z')
        self.assertFalse(record.exists())

    def test_android_caller_lost_during_startup(self):
        for command, script in {
            'emulator': """import sys, time
from pathlib import Path
Path('nonce').write_text(sys.argv[-1].split('=')[1])
for _ in range(500):
    if Path('killed').exists():
        break
    time.sleep(.02)
""",
            'adb': """import sys, time
from pathlib import Path
if sys.argv[1] == 'devices':
    print('List of devices attached')
    if Path('nonce').exists():
        print('emulator-5554 device')
elif sys.argv[-1] == 'wait-for-device':
    for _ in range(500):
        if Path('continue').exists():
            break
        time.sleep(.02)
elif sys.argv[-1] == 'qemu.review':
    print(Path('nonce').read_text())
elif sys.argv[-1].endswith('/boot_id'):
    print('01234567-aaaa-bbbb-cccc-abcdef012345')
elif sys.argv[-2:] == ['emu', 'kill']:
    Path('killed').touch()
else:
    sys.exit(1)
""",
        }.items():
            tool = self.root / command
            tool.write_text('#!/usr/bin/env python3\n' + script)
            tool.chmod(0o700)
        record = self.home / 'android.booted.test'
        proc = self.invoke('manual', 'boot', 'android', str(record), 'emulator-5554', 'Lab', 'off')
        try:
            for _ in range(500):
                if (self.root / 'nonce').exists() or proc.poll() is not None:
                    break
                time.sleep(.01)
            self.assertTrue((self.root / 'nonce').exists())
            proc.kill()
            self.assertEqual(proc.wait(3), -signal.SIGKILL)
        finally:
            (self.root / 'continue').touch()
            _, err = proc.communicate(timeout=10)
        self.assertTrue((self.root / 'killed').exists(), err)
        self.assertFalse(record.exists())
        self.assertFalse((self.home / 'android.lock.taking').exists())

    def test_device_free_run_without_session_identity(self):
        source = (SCRIPT.parent / 'task-run.sh').read_text()
        start = source.index('start_run() {')
        function = source[start:source.index('\n}', start) + 2]
        script = function + """
manual_owner() { return 1; }
process_started() { return 1; }
batch_task() { return 1; }
git() { echo fixture; }
REVIEW_DIR=.review PAST_LIMIT=false EPOCH=1
start_run autotests '{}'
jq -e '.owner == null and .pid_started == ""' "$RUN_DIR/running.json"
"""
        result = sp.run(['bash', '-c', script], env=self.env, cwd=self.root, capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_ended_gate_cannot_use_inherited_lock_to_start(self):
        (self.root / 'continue').touch()
        gate = sp.Popen([sys.executable, '-c', 'pass'])
        gate.wait()
        script = """
exec 9<>"$2/ios.run.ended"
python3 -c 'import fcntl, os; fcntl.flock(9, fcntl.LOCK_EX); os.lseek(9, 123, 0)' || exit 1
REVIEW_RUN_LEASE=ios.run.ended python3 -B "$1" "$2" take "$3" "$4" 1
"""
        result = sp.run(['bash', '-c', script, 'test', SCRIPT, self.home, MODEL, RUNTIME],
                        cwd=self.root, env=dict(self.env, REVIEW_GATE_PID=str(gate.pid)),
                        capture_output=True, text=True, timeout=10)
        self.assertEqual(result.returncode, 143, result.stderr)
        self.assertFalse((self.root / 'started').exists())

    def test_manual_launch_respects_outside_occupancy(self):
        self.env['REVIEW_IOS_SLOTS'] = '1'
        for marker in ('outside', 'second-list', 'continue'):
            (self.root / marker).touch()
        record = self.home / 'ios.booted.test'
        proc = self.invoke('manual', 'boot', 'ios', str(record), DEVICE, '', 'off')
        _, err = proc.communicate(timeout=10)
        self.assertEqual(proc.returncode, 75, err)
        self.assertFalse((self.root / 'started').exists())
        self.assertFalse(record.exists())

    def test_transfer_before_cleanup(self):
        self.check_transfer('off', before=True)

    def check_transfer(self, action, before=False):
        lock = self.home / 'ios.lock'
        lock.mkdir()
        git = self.root / '.git'
        checkout = [str(git), git.stat().st_dev, git.stat().st_ino]
        owner = dict(root=str(self.root), checkout=checkout)
        lease = dict(pid=123, pid_started='previous', since=1)
        session = json.loads(sp.check_output([sys.executable, SCRIPT, self.home, 'manual-owner'],
                                             cwd=self.root, env=self.env))['session']
        deadline = 2 if action == 'watch' else time.time() + 120
        lease['session'] = session
        holder = dict(**owner, **lease, kind='agent', until=deadline)
        (lock / 'holder').write_text(json.dumps(holder))
        path = self.root / 'state'
        path.write_text(json.dumps(dict(json.loads(path.read_text()), state='Booted',
                                        tag='original', lastBootedAt='2025-03-01T10:00:00Z')))
        record = self.home / 'ios.booted.test'
        proof = [RUNTIME, 'QA', MODEL, 'original', '2025-03-01T10:00:00Z']
        record.write_text(json.dumps(dict(**owner, lease=lease, devices=[DEVICE], proof={DEVICE: proof})))
        if before:
            self.env['CODEX_THREAD_ID'] = 'replacement'
            replacement = json.loads(sp.check_output([sys.executable, SCRIPT, self.home, 'manual-owner'],
                                                     cwd=self.root, env=self.env))['session']
            self.assertNotEqual(session, replacement)
            (lock / 'holder').write_text(json.dumps(dict(holder, session=replacement)))
        else:
            replacement = 'replacement'
            (self.root / 'transfer').touch()
        token = None
        if action == 'watch':
            token = 'a' * 64
            holder.update(watched={DEVICE: proof}, watch_key=hashlib.sha256(token.encode()).hexdigest())
            (lock / 'holder').write_text(json.dumps(holder))
            identity = [owner['root'], checkout, session, lease]
            def digest(value):
                return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()
            expected = digest(identity) + ':' + digest([identity, DEVICE, proof])
            proc = sp.Popen([sys.executable, '-B', SCRIPT, self.home, 'exclusive', 'ios', record,
                             'watch', expected], cwd=self.root, env=self.env, stdin=sp.PIPE,
                            stdout=sp.DEVNULL, stderr=sp.PIPE, text=True)
        else:
            proc = self.invoke('manual', action, 'ios', str(record), DEVICE, '', 'platform')
        _, err = proc.communicate(input=token, timeout=10)
        self.assertEqual(json.loads((lock / 'holder').read_text())['session'], replacement, err)
        self.assertNotEqual(proc.returncode, 0)
        self.assertFalse((self.root / 'stopped').exists())
        self.assertTrue(record.exists())

    def test_watcher_cannot_follow_session_transfer(self):
        self.check_transfer('watch')

    def test_manual_off_cannot_follow_session_transfer(self):
        self.check_transfer('off')

    def test_manual_confirmation_cannot_follow_session_transfer(self):
        self.check_transfer('booted')

    def test_targeted_release_rechecks_checkout_after_boot_lookup(self):
        self.take(None)
        (self.root / 'replace-checkout').touch()
        release = self.invoke('release')
        _, err = release.communicate(timeout=10)
        self.assertTrue((self.root / '.git-old').exists())
        self.assertNotEqual(release.returncode, 0, err)
        self.assertFalse((self.root / 'stopped').exists())

    def test_failed_inspection_keeps_peer_record(self):
        record = self.root / '.review/runs/peer/running.json'
        record.parent.mkdir(parents=True)
        data = dict(root=str(self.root), owner=dict(session='other'),
                    pid=os.getpid(), pid_started='unknown')
        record.write_text(json.dumps(data))
        ps = self.root / 'ps'
        ps.write_text('#!/bin/sh\nexit 1\n')
        ps.chmod(0o700)
        proc = sp.run([SCRIPT.with_name('stop.sh')], cwd=self.root, env=self.env,
                      capture_output=True, timeout=10)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(record.exists())
        self.assertEqual(json.loads(record.read_text()), data)

    def test_targeted_release_rechecks_owner_after_discovery(self):
        self.take(None)
        (self.root / 'replace-entry').touch()
        release = self.invoke('release')
        _, err = release.communicate(timeout=10)
        self.assertNotEqual(release.returncode, 0, err)
        self.assertFalse((self.root / 'stopped').exists())
        self.assertEqual(json.loads(self.registry.read_text())[DEVICE]['session'], 'another')

    def test_renew_after_transfer(self):
        self.take(None)
        (self.root / 'replace-entry').touch()
        proc = self.invoke('take', MODEL, RUNTIME, '1')
        _, err = proc.communicate(timeout=10)
        self.assertNotEqual(proc.returncode, 0, err)
        self.assertEqual(json.loads(self.registry.read_text())[DEVICE]['session'], 'another')

    def test_created_but_running(self):
        self.registry.write_text('{}')
        proc = self.invoke('take', MODEL, RUNTIME, '1')
        _, err = proc.communicate(timeout=10)
        self.assertEqual(json.loads((self.root / 'state').read_text())['tag'], 'peer')
        self.assertNotEqual(proc.returncode, 0, err)
        self.assertNotIn(DEVICE, json.loads(self.registry.read_text()))
        self.assertFalse((self.root / 'stopped').exists())

    def test_retire_manual_replacement(self):
        record = self.home / 'ios.booted.test'
        (self.root / 'continue').touch()
        for action in ('boot', 'off'):
            proc = self.invoke('manual', action, 'ios', str(record), DEVICE, '', 'off')
            _, err = proc.communicate(timeout=10)
            self.assertEqual(proc.returncode, 0, err)
            path = self.root / 'state'
            path.write_text(json.dumps(dict(json.loads(path.read_text()), tag='peer')))
        self.assertFalse(record.exists())
        self.assertFalse((self.root / 'stopped').exists())

    def test_outside_launch_consumes_last_slot_before_boot(self):
        self.env['REVIEW_IOS_SLOTS'] = '1'
        (self.root / 'outside').touch()
        (self.root / 'continue').touch()
        take = self.invoke('take', MODEL, RUNTIME, '1')
        _, err = take.communicate(timeout=10)
        self.assertEqual(take.returncode, 75, err)
        self.assertFalse((self.root / 'started').exists())
        self.assertNotIn('owner', json.loads(self.registry.read_text())[DEVICE])

    def test_empty_run_marker_keeps_manual_session_across_commands(self):
        self.take(None)
        review = self.root / '.review'
        review.mkdir()
        (review / 'land.conf').write_text('E2E_LOCK=platform\n')
        env = dict(self.env, HOME=str(self.root), DEVICE_LOCK_DIR=str(self.home), REVIEW_RUN_LEASE='')

        def device(*args, **changes):
            return sp.run([SCRIPT.with_name('device.sh'), *args], cwd=self.root, timeout=10,
                          env=dict(env, **changes), capture_output=True, text=True)

        refused = device('off', 'ios', DEVICE, CODEX_THREAD_ID='another')
        self.assertNotEqual(refused.returncode, 0)
        self.assertFalse((self.root / 'stopped').exists())
        for args in [('booted', 'ios', 'ios', DEVICE), ('off', 'ios'), ('off', 'ios', DEVICE),
                     ('release', 'ios')]:
            result = device(*args)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual((self.root / 'stopped').exists(), args[0] != 'booted', args)
        self.assertNotIn('owner', json.loads(self.registry.read_text())[DEVICE])

    def test_targeted_confirmation_rechecks_gate_after_discovery(self):
        self.env.pop('REVIEW_RUN_LEASE', None)
        self.take(None)
        args = ('manual', 'booted', 'ios', str(self.home / 'ios.booted.test'), DEVICE, '', 'platform')
        current = self.invoke(*args)
        self.assertEqual(current.communicate(timeout=10)[1], '')
        self.assertEqual(current.returncode, 0)
        (self.root / 'transfer').touch()
        stale = self.invoke(*args)
        _, err = stale.communicate(timeout=10)
        holder = json.loads((self.home / 'ios.lock/holder').read_text())
        self.assertEqual(holder['token'], 'replacement', err)
        self.assertNotEqual(stale.returncode, 0, err)
        self.assertFalse((self.root / 'stopped').exists())

    def test_success(self):
        entry = self.take(None)
        self.assertEqual(entry['boot'][-1], '2025-03-01T10:00:00Z')
        self.assertGreater(entry['until'], time.time())


if __name__ == '__main__':
    unittest.main()
