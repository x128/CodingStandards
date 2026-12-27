"""Bound device operations and gaps in a device test stream, never the build or the whole suite."""
from collections import defaultdict
from contextlib import ExitStack
import json
import math
import os
import re
import selectors
import signal
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET


def seconds(name, default):
    value = float(os.environ.get(name, default))
    if not math.isfinite(value) or value <= 0:
        raise ValueError(f"{name} must be positive")
    return value


class Instrumentation:
    """AndroidJUnitRunner raw status bundles, one per start or result."""
    def __init__(self, device):
        self.fields = {}
        self.suite = ET.Element("testsuite", hostname=device)
        self.complete = False
        self.expected = None
        self.failed = False

    def event(self, line):
        line = line.rstrip(b"\r")
        if line.startswith(b"INSTRUMENTATION_CODE: "):
            self.complete = line == b"INSTRUMENTATION_CODE: -1"
        field = re.fullmatch(rb"INSTRUMENTATION_STATUS: (class|test|numtests)=(.+)", line)
        if field:
            self.fields[field[1]] = field[2]
        if not line.startswith(b"INSTRUMENTATION_STATUS_CODE: "):
            return
        fields, self.fields = self.fields, {}
        code = line.split()[-1]
        if b"numtests" in fields:
            self.expected = int(fields[b"numtests"])
        if b"class" not in fields or b"test" not in fields:
            return
        name = fields[b"class"], fields[b"test"]
        if code == b"1":
            return name, b"started"
        if code == b"2":  # in progress
            return
        case = ET.SubElement(self.suite, "testcase", classname=name[0].decode(errors="replace"),
                             name=name[1].decode(errors="replace"))
        if code in (b"-3", b"-4"):
            ET.SubElement(case, "skipped")
        elif code != b"0":
            ET.SubElement(case, "failure")
            self.failed = True
        return name, b"finished"


def save_interruption(marker, device, reason, cases):
    # A project harness can be stopped as soon as the complete evidence is visible.
    with tempfile.NamedTemporaryFile(mode="w", dir=os.path.dirname(marker) or ".") as record:
        record.write(f"{device}: {reason}\n")
        for case, outcome, launch in cases:
            row = dict(test=case, outcome=outcome, launch=launch)
            record.write(json.dumps(row) + "\n")
        record.flush()
        os.link(record.name, marker)


# Wait for the rest of a split write before accepting an outcome without a newline.
# A decimal point inside a duration is not a terminator. Decorations still end a
# case timeout, but only LaunchFailures can confirm a launch failure.
final_result = re.compile(
    rb"Test [Cc]ase '.+' (?:passed|failed|skipped)(?: on '.+')?"
    rb"(?: \([0-9]+(?:\.[0-9]+)? seconds?\))?(?:\.? (?!\([0-9]+\.\s*$).+)?\.\s*$")


def selected_device(args):
    targets = [device_name(args[i+1]) if i+1 < len(args) else None
               for i, flag in enumerate(args) if flag == "-destination"]
    targets = list(dict.fromkeys(targets))
    if len(targets) > 1:
        return "iOS candidates: " + ", ".join(t or "unknown" for t in targets)
    return targets[0] if targets else None


def device_name(spec):
    fields = {}
    for part in spec.split(","):
        key, _, value = part.partition("=")
        fields[key.strip()] = value.strip()
    return fields.get("id") or fields.get("name")


class LaunchFailures:
    """Count failed XCTest cases, never log lines or generic test timeouts."""
    limit = 3
    app = rb"""(?:'[^']+'|"[^"]+"|[\w-]+(?:\.[\w-]+)+)"""
    problem = re.compile(
        rb"(?:Application " + app + rb" does not have a process ID|"
        rb"(?:(?:Failed|Unable) to|Could not) launch (?:the )?app(?:lication)?(?: " + app + rb")?|"
        rb"Timed out waiting for (?:the )?application(?: " + app + rb")? to launch)"
        rb"(?:[.:] .*|[.:]| because .+)?", re.I)

    @classmethod
    def confirmed(cls, message):
        return bool(cls.problem.fullmatch(message.strip())
                    and not re.search(rb"\bXCT(?:Assert\w*|Fail)\b", message))

    timestamp = re.compile(
        rb"^\s*(?:\d{4}-\d{2}-\d{2}[T ])?\d{2}:\d{2}:\d{2}(?:[.,]\d+)?(?:Z|[+-]\d{2}:?\d{2})?\s+")
    worker = re.compile(
        rb"^\[(?:\d+(?:/\d+)?|(?:worker|runner|device)[- :#]+[\w.-]+)\]\s+", re.I)
    # XCTest can report a path relative to the build machine, outside this checkout.
    diagnostic = re.compile(
        rb"^(?:(?P<path>/[^:]+|[\w.-][^:]*)"
        rb":\d+(?::\d+)?: )?error: (?P<detail>.+)$")

    # Reporters can quote old failures in a line that ends in a valid XCTest
    # diagnostic. Only inspect the leading prose, never the test's own message.
    # A relative path can look identical to a quotation. Treat a bare
    # introductory participle as prose only in lower case. Explicit paths
    # beginning with ./ or / disambiguate directory names.
    report = rb"(?:run|log|report|result|output|failure|error|message|diagnostic)"
    provenance = re.compile(
        rb"\b(?:(?:prior|earlier|previous|last|old)\s+" + report + rb"\b|"
        rb"(?<=\s)(?-i:" + report + rb")\s+|"
        rb"^(?-i:\w+\s+of)\s+|(?:archive|copy|excerpt|quote|snapshot)\s+of|^(?:from|according to)\s+|"
        + report + rb"\s+(?:from|in)\s+|"
        rb"(?:archived|copied|quoted|replayed|recorded)\b.*\s+from\s+|"
        rb"(?:^|(?<=\s))(?-i:archived|copied|quoted|replayed|recorded)\s+)", re.I)

    @classmethod
    def source_path(cls, path):
        if not path:
            return True
        if b"\0" in path or b" /" in path:
            return False
        first = path.partition(b"/")[0]
        if b" " not in first:
            return True
        # The observer's checkout may differ from the build directory. A relative
        # source location needs a file extension, not a local directory lookup.
        return not cls.provenance.search(first) and bool(re.search(rb"(?:^|/)[^/]+\.\w+$", path))

    outcome = re.compile(rb"^Test [Cc]ase '(.+)' (started|passed|failed|skipped)\b")

    def __init__(self, record=False):
        self.completed = [] if record else None
        self.reset()

    def reset(self):
        self.kinds = {}
        self.streak = 0
        self.counts = {}
        self.destination = None
        self.device_labels = {}
        self.banner = None
        self.banners = {}
        self.assigned = {}
        self.unassigned = None
        self.fresh_start = False
        self.observed = 0
        self.by_start = {}

    def active(self, worker, device, name):
        exact = worker, device, name
        if exact in self.kinds and worker and device:
            return exact
        matches = [key for key in self.kinds if key[2] == name
                   and (not worker or not key[0] or worker == key[0])
                   and (not device or not key[1] or device == key[1])]
        return matches[0] if len(matches) == 1 else None

    def reason(self):
        reason = f"device unavailable after {self.limit} consecutive app launch failures; tests incomplete"
        if self.banner and not self.destination and len(self.banners) > 1:
            count, _ = self.by_start.get(self.banner.casefold(), (0, False))
            if count >= self.limit:
                reason += f"; starts indicate {self.banner} (results unlabelled)"
        return reason

    def affected_device(self, requested=None, candidates=None):
        if self.destination:
            return self.destination
        if self.unassigned:
            return candidates or f"iOS {self.unassigned.decode()} (device unknown)"
        if self.observed >= self.limit:
            return self.banner
        if candidates and len(self.banners) != 1:
            return candidates
        if len(self.banners) > 1:
            return "iOS candidates: " + ", ".join(self.banners.values())
        if self.banner and requested and self.banner.casefold() != requested.casefold():
            return f"requested {requested}, started on {self.banner}"
        return self.banner or requested or "iOS (unknown device, configure E2E_IOS_TARGETED)"

    def parse_prefix(self, line):
        worker = device = None
        line = line.strip()
        while True:
            prefix = self.timestamp.match(line) or self.worker.match(line)
            if not prefix:
                break
            if prefix.re is self.worker and b"/" not in prefix[0]:
                tag = prefix[0].strip()
                label = re.fullmatch(rb"\[device[- :#]+([\w.-]+)\]", tag, re.I)
                if label and label[1].lower() == b"unknown":
                    pass
                elif label:
                    device = label[1].lower()
                    self.device_labels[device] = label[1].decode()
                else:
                    worker = tag.lower()
            line = line[prefix.end():]
        return line, worker, device

    def observe(self, line, *, held=None, parsed=None):
        line, worker, device = parsed or self.parse_prefix(line)
        started = re.fullmatch(rb"Testing started on '(.+)'", line)
        if started:
            current = started[1].decode(errors="replace")
            if worker:
                if worker in self.assigned and self.assigned[worker] != current:
                    self.kinds = {k: v for k, v in self.kinds.items() if k[0] != worker}
                self.counts.pop(worker, None)
                self.assigned[worker] = current
            if not self.banner or current.casefold() != self.banner.casefold():
                self.banners.setdefault(current.casefold(), current)
                # A request can spawn multiple workers. Never transfer an anonymous
                # diagnosis to another worker, even with one requested destination.
                self.counts.pop(None, None)
                self.kinds = {key: value for key, value in self.kinds.items()
                              if key[1] or key[0] in self.assigned or value is None
                              or (worker and key[0] and worker != key[0])}
                self.banner = current
                self.observed = 0
            self.fresh_start = True
            self.started_by = worker
            return None
        event = self.outcome.match(line)
        if not event:
            diagnostic = self.diagnostic.fullmatch(line)
            if not diagnostic:
                return None
            path = diagnostic["path"]
            detail = diagnostic["detail"]
            name, sep, message = detail.partition(b" : ")
            key = self.active(worker, device, name) if sep else None
            if not sep or not name or not self.source_path(path):
                return None
            launch = self.confirmed(message)
            if key:
                prior = self.kinds.pop(key)
                self.kinds[worker or key[0], device or key[1], name] = prior is not False and launch
            return None
        name, state = event.groups()
        where = re.fullmatch(rb" on '(.+)'(?: \([0-9.]+ seconds?\))?\.?", line[event.end():])
        result = where[1].decode(errors="replace") if where else None
        if result and (not result.isprintable() or result.casefold() == "unknown"):
            result = None
        if state == b"started":
            marked = self.device_labels.get(device)
            conflict = marked and result and marked.casefold() != result.casefold()
            if result and not conflict:
                device = result.encode().lower()
                self.device_labels[device] = result
            self.kinds[worker, device, name] = False if conflict else None
        else:
            key = self.active(worker, device, name)
            launch = self.kinds.pop(key, None)
            # Unknown outcome decorations can break a streak but never confirm one.
            failed = (state == b"failed" and launch is True and bool(re.fullmatch(
                rb"(?: on '.+')?(?: \([0-9.]+ seconds?\))?\.?", line[event.end():])))
            device = device or (key and key[1])
            marked = self.device_labels.get(device)
            reporter = worker or (key and key[0])
            labels = [label for label in (result, marked, self.assigned.get(reporter)) if label]
            destination = labels[0] if labels else None
            if len({label.casefold() for label in labels}) > 1:
                # Conflicting assignments cannot confirm a failure on either device.
                failed = False
                destination = None
            self.destination = destination
            # A different worker's banner supplies neither this worker's identity nor a reset.
            self.unassigned = reporter if not destination and reporter and self.assigned else None
            if failed and held and not self.unassigned and len(self.banners) <= 1:
                destination = destination or self.banner or held
            identity = destination.casefold() if destination else self.unassigned
            if not failed:
                if identity:
                    self.counts.pop(identity, None)
                    self.counts.pop(None, None)
                else:
                    self.counts.clear()
                self.streak = 0
            else:
                self.streak = self.counts.get(identity, 0) + 1
                self.counts[identity] = self.streak
            # Multiple workers can start before any results. Only name a single
            # one if each anonymous failure followed its own matching start.
            matching = self.fresh_start and (not reporter or not self.started_by or reporter == self.started_by)
            self.observed = self.observed + 1 if failed and matching and not self.destination else 0
            # Consecutive anonymous cases can arrive in batches. Count within
            # each banner, separately from explicitly assigned devices. Keep
            # the candidates if one banner covers several anonymous outcomes.
            if failed and self.banner and not labels and not self.unassigned:
                key = self.banner.casefold()
                count, confirmed = self.by_start.get(key, (0, True))
                self.by_start[key] = count + 1, confirmed and matching
                if count + 1 >= self.limit:
                    self.streak = count + 1
                    if confirmed and matching:
                        self.destination = self.banner
            else:
                self.by_start.clear()
            self.fresh_start = False
            if self.completed is not None:
                self.completed.append((name.decode(errors="replace"), state.decode(), failed))


def start_xctest(args, resources, launch):
    """Two opens of one FIFO preserve write order and distinguish stdout from stderr."""
    with tempfile.TemporaryDirectory() as directory:
        path = os.path.join(directory, "output")
        os.mkfifo(path)
        reader = resources.enter_context(os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK), "rb", 0))
        stdout = resources.enter_context(open(path, "wb", buffering=0))
        stderr = resources.enter_context(open(path, "wb", buffering=0))

    if sys.platform == "darwin":
        lost_stdout = darwin_writer(stdout)
    else:
        import fcntl

        # Linux flock belongs to the open file description. It survives dup and
        # fork until the last stdout writer closes, independently of stderr.
        fcntl.flock(stdout, fcntl.LOCK_EX | fcntl.LOCK_NB)

        def lost_stdout():
            try:
                fcntl.flock(reader, fcntl.LOCK_SH | fcntl.LOCK_NB)
            except BlockingIOError:
                return False
            return True

    child = launch(stdout, stderr)
    if sys.platform != "darwin":
        stdout.close()
    stderr.close()
    child.stdout = reader
    return child, lost_stdout


def darwin_writer(stdout):
    import ctypes

    # Darwin sys/proc_info.h: proc_fileinfo starts with open flags and status.
    proc_pidfdinfo = ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidfdinfo
    PROC_PIDFDVNODEINFO = 1
    PROC_FP_SHARED = 1
    info = (ctypes.c_uint32 * 1024)()
    def lost_stdout():
        # stderr alone can keep the FIFO alive. The original stdout stream ends when
        # all copies of its writer, including inherited or duplicated ones, close.
        if stdout.closed:
            return True
        size = proc_pidfdinfo(os.getpid(), stdout.fileno(), PROC_PIDFDVNODEINFO,
                              info, ctypes.sizeof(info))
        if size >= 8 and not info[1] & PROC_FP_SHARED:
            stdout.close()
        return stdout.closed

    return lost_stdout


def run(device, args):
    with ExitStack() as resources:
        return run_command(device, args, resources)


def run_command(device, args, resources):
    report = None
    if args[0] == "--junit":
        report, args = args[1], args[2:]
    inventory = args == ["adb", "devices"]
    android = args[0] == "adb" and args[3:6] == ["shell", "am", "instrument"]
    if report and not android:
        raise ValueError("--junit requires adb instrumentation")
    runner = Instrumentation(device) if android else None
    tests = android or (args[0] == "xcodebuild" and "test-without-building" in args)
    if not tests and args[0] not in ("adb", "xcrun"):
        raise ValueError("expected adb, xcrun or xcodebuild test-without-building")
    if args[0] == "adb" and not inventory and (len(args) < 4 or args[1:3] != ["-s", device]):
        raise ValueError("use adb -s DEVICE COMMAND on the held device")
    # A timeout does not establish ownership. Shutdown needs a verified launch.
    if args[0] == "xcrun":
        if len(args) < 3 or args[1] != "simctl" or not args[2].isidentifier():
            raise ValueError("expected xcrun simctl COMMAND")
        if args[2] == "shutdown":
            raise ValueError("use device.sh off ios DEVICE to verify ownership")
        if args[2] == "delete":
            raise ValueError("device.sh created ios DEVICE checks one simulator. "
                             "device.sh delete ios covers all temporary simulators recorded by this copy")
    if args[0] == "adb" and not inventory:
        if args[3].startswith("-") or args[3] == "kill-server":
            raise ValueError("expected a command for one Android device")
        if args[3] == "emu":
            command = " ".join(args[4:])
            if "\n" in command or "\r" in command:
                raise ValueError("expected one emulator command")
            if command.split()[:1] == ["kill"]:
                raise ValueError("use device.sh off android android DEVICE to verify ownership")
    if tests:
        limit = seconds("DEVICE_IDLE_TIMEOUT", 240)
        phase = "before first test"
    else:
        limit = seconds("DEVICE_COMMAND_TIMEOUT", 120)
        if inventory or args[0] == "xcrun":
            phase = " ".join(args[:3])
        else:
            phase = "adb " + " ".join(args[3:5] if args[3] in ("shell", "emu") else args[3:4])

    def diagnostic(message, target=device):
        # A stalled log reader must not also block the timeout diagnostic.
        try:
            blocking = os.get_blocking(2)
            os.set_blocking(2, False)
            try:
                os.write(2, f"{target}: {message}\n".encode())
            finally:
                os.set_blocking(2, blocking)
        except OSError:
            pass

    def timeout(reason, seconds):
        # The final wait can cross both a handoff and a deadline.
        if verify:
            try:
                verify()
            except command_lease.Lost as error:
                return lost(error)
        diagnostic(f"{reason} after {seconds:g}s")
        return 124

    marker = os.environ.get("E2E_LAUNCH_FAILURE")
    launches = LaunchFailures(bool(marker))
    events = None

    def unavailable(target, cases, reason=None):
        reason = reason or launches.reason()
        diagnostic(reason, target)
        if marker:
            try:
                save_interruption(marker, target, reason, cases)
            except FileExistsError:
                pass  # The first interruption is authoritative.
            except OSError as error:
                diagnostic(f"could not save interruption: {error}")
        return 75

    def lost(error):
        # The harness may swallow the exit code and leave a passing report.
        # Publish only after the finally block has stopped our command group.
        cases = events.results if events else launches.completed
        resources.callback(unavailable, device, cases, str(error))
        return 75

    def finish():
        if verify:
            try:
                verify()
            except command_lease.Lost as error:
                return lost(error)
        result = child.wait()
        if events and events.poll(final=True):
            return unavailable(target_hint or device, events.results)
        if runner:
            if report:
                ET.ElementTree(runner.suite).write(report, encoding="utf-8")
            count = len(runner.suite)
            incomplete = not count or runner.expected not in (None, count) or active
            if result == 0 and (not runner.complete or incomplete or runner.failed):
                return 1
        return result if result >= 0 else 128 - result

    cancelled = 0
    forwarding = False

    def stop(sig, frame):
        nonlocal cancelled
        if sig != signal.SIGALRM:
            cancelled = sig
        if forwarding and sig == signal.SIGALRM and verify:
            # Even a full pipe must not keep the previous owner's child alive.
            verify()
            remaining = write_deadline - time.monotonic()
            if remaining > 0:
                signal.setitimer(signal.ITIMER_REAL, min(.1, remaining))
                return
        if forwarding:
            raise TimeoutError("output interrupted")

    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP, signal.SIGALRM):
        signal.signal(sig, stop)

    import command_lease
    try:
        verify = command_lease.guard(device, args, resources)
    except (command_lease.Lost, OSError, ValueError, TypeError) as error:
        return lost(error)

    def launch(stdout, stderr):
        # Ownership may have changed during checkout lookup, event setup or FIFO creation.
        if verify:
            verify()
        return subprocess.Popen(args, start_new_session=True, stdout=stdout, stderr=stderr)

    try:
        if tests and not android:
            from xctest_events import attach

            args = list(args)
            events = attach(args, resources, LaunchFailures)
            child, lost_stdout = start_xctest(args, resources, launch)
        else:
            child = launch(subprocess.PIPE if tests else None, subprocess.PIPE if tests else None)
            for pipe in (child.stdout, child.stderr):
                if pipe is not None:
                    resources.enter_context(pipe)
    except command_lease.Lost as error:
        return lost(error)

    try:
        # A managed command can leave workers behind after its leader exits.
        # Keep the group ID reserved through the last ownership check in finish.
        try:
            exited = command_lease.exit_notice(child.pid, resources) if verify else None
        except (OSError, command_lease.Lost) as error:
            return lost(error)
        ended = False
        until = time.monotonic() + limit
        active = defaultdict(list)
        case_limit = seconds("DEVICE_CASE_TIMEOUT", 1800) if tests else None
        requested = selected_device(args) if tests and not android else None
        candidates = requested if requested and requested.startswith("iOS candidates: ") else None
        target_hint = None if candidates else requested or device
        fragments = defaultdict(bytes)
        timed_fragment = False
        last_output = time.monotonic()
        draining = False
        with selectors.DefaultSelector() as stream:
            if tests:
                for pipe in (child.stdout, child.stderr):
                    if pipe is not None:
                        stream.register(pipe, selectors.EVENT_READ)
            # Busy output should not cause a filesystem lookup for every chunk.
            next_check = 0
            while not cancelled:
                if verify and time.monotonic() >= next_check:
                    try:
                        verify()
                        next_check = time.monotonic() + .1
                    except command_lease.Lost as error:
                        return lost(error)
                if events and events.poll():
                    return unavailable(target_hint or device, events.results)
                if stream.get_map():
                    ready = stream.select(max(0, next_check - time.monotonic()) if verify else .1)
                    if not ready:
                        ended = exited() if exited else child.poll() is not None
                    if not ready and ended:
                        # The runner can write and exit between select and poll.
                        ready = stream.select(0)
                        if not ready and (android or not any(final_result.search(f) for f in fragments.values())):
                            return finish()
                    chunks = [(key, os.read(key.fd, 65536)) for key, _ in ready]
                    deadline = min(t[0] for t in active.values()) + case_limit if active else until
                    if not android and tests and not ready and (
                            ended or time.monotonic() >= min(last_output + .5, deadline)):
                        chunks = [(key, None) for key in stream.get_map().values()
                                  if final_result.search(fragments[key.fd])]
                    for key, data in chunks:
                        if data == b"" and not android and final_result.search(fragments[key.fd]):
                            data = None  # drain before unregistering the pipe on the next EOF
                        if data == b"":
                            stream.unregister(key.fileobj)
                            if active and key.fileobj is child.stdout:
                                if android:
                                    runner.failed = True
                                phase = "lost test output"
                                active.clear()
                                until = time.monotonic() + limit
                        else:
                            if data is not None:
                                last_output = time.monotonic()
                                output = sys.stdout if key.fileobj is child.stdout else sys.stderr
                                try:
                                    write_deadline = time.monotonic() + limit
                                    forwarding = True
                                    signal.setitimer(signal.ITIMER_REAL, min(.1, limit) if verify else limit)
                                    pending = memoryview(data)
                                    while pending:
                                        pending = pending[os.write(output.fileno(), pending):]
                                except command_lease.Lost as error:
                                    return lost(error)
                                except TimeoutError:
                                    if cancelled:
                                        return 128 + cancelled
                                    return timeout(f"{args[0]} test output stalled", limit)
                                finally:
                                    signal.setitimer(signal.ITIMER_REAL, 0)
                                    forwarding = False
                            lines = (fragments[key.fd] + (data or b"\n")).split(b"\n")
                            fragment = lines.pop()[-4096:]
                            fragments[key.fd] = fragment
                            # A complete result can arrive without a newline. Advance the
                            # watchdog once, even if stderr keeps appending bytes. Only
                            # a drained line can confirm a launch failure.
                            timed = timed_fragment
                            if lines:
                                timed_fragment = False
                            partial = not android and not timed_fragment and (
                                final_result.search(fragment) or re.search(
                                    rb"Test [Cc]ase '.+' (?:passed|failed|skipped)\b.* seconds?\)\.", fragment))
                            end = len(lines)
                            if partial:
                                lines.append(fragment)
                                timed_fragment = True
                            for index, line in enumerate(lines):
                                already_timed = timed and index == 0
                                if android:
                                    event = runner.event(line) if key.fileobj is child.stdout else None
                                else:
                                    # Keep the existing timeout semantics for decorated runner output.
                                    event = re.search(rb"Test [Cc]ase '(.+)' (started|passed|failed|skipped)\b", line)
                                    if index < end and events is None:
                                        launches.observe(line, held=target_hint)
                                    if launches.streak >= launches.limit:
                                        target = launches.affected_device(target_hint, candidates)
                                        return unavailable(target, launches.completed)
                                if already_timed or not event:
                                    continue
                                name, state = event if android else event.groups()
                                if state == b"started":
                                    active[name].append(time.monotonic())
                                else:
                                    if name in active:
                                        active[name].pop(0)
                                        if not active[name]:
                                            del active[name]
                                    until = (last_output if data is None else time.monotonic()) + limit
                                    phase = "between tests or after the last result"
                elif exited:
                    if exited(.1):
                        return finish()
                    next_check = 0
                else:
                    try:
                        child.wait(timeout=.1)
                        return finish()
                    except subprocess.TimeoutExpired:
                        next_check = 0
                # Give a complete buffered outcome one drain before declaring it missing.
                if (not draining and stream.get_map() and not android and tests and ready
                        and time.monotonic() >= deadline
                        and any(final_result.search(f) for f in fragments.values())):
                    draining = True
                    continue
                draining = False
                if active and not android and lost_stdout():
                    phase = "lost test output"
                    active.clear()
                    until = time.monotonic() + limit
                if active and time.monotonic() - min(t[0] for t in active.values()) >= case_limit:
                    return timeout("missing test result", case_limit)
                if not active and time.monotonic() >= until:
                    return timeout(f"{phase} timed out", limit)
        return 128 + cancelled
    finally:
        if child.returncode is None:
            # Keep the process leader unreaped until escalation so its ID cannot be recycled.
            for sig in (signal.SIGTERM, signal.SIGKILL):
                try:
                    os.killpg(child.pid, sig)
                except ProcessLookupError:
                    break
                except PermissionError as error:
                    # Darwin can deny a signal while the last child is already exiting.
                    try:
                        child.wait(timeout=.2)
                    except subprocess.TimeoutExpired:
                        raise error
                    break
                if sig == signal.SIGTERM:
                    time.sleep(.2)
            child.wait()


if __name__ == "__main__":
    try:
        sys.exit(run(sys.argv[1], sys.argv[2:]))
    except (OSError, ValueError, IndexError) as error:
        sys.exit(f"device_time.py DEVICE COMMAND ...: {error}")
