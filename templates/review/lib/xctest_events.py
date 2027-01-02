"""Correlate serial XCTest completions with the issues emitted for the same action."""
from collections import defaultdict, deque
import json
import os
import sys
import tempfile


def attach(args, resources, failures):
    """Use a separate stream for a serial test action with a result bundle."""
    parallel = "-parallel-testing-enabled"
    if ("-resultBundlePath" not in args or args.count("-destination") > 1
            or args.count(parallel) != 1 or args[args.index(parallel) + 1:][:1] != ["NO"]):
        return None
    option = "-resultStreamPath"
    if option in args:
        index = args.index(option) + 1
        if index >= len(args) or args.count(option) != 1:
            return None
        path = args[index]
        # Never truncate or consume a caller's existing stream, FIFO or device.
        if not os.path.isfile(path) or os.path.getsize(path):
            return None
        source = resources.enter_context(open(path, "rb"))
    else:
        folder = resources.enter_context(tempfile.TemporaryDirectory())
        path = os.path.join(folder, "events")
        source = resources.enter_context(open(path, "x+b"))
        args.extend([option, path])

    token = os.environ.get("E2E_IOS_LOG_TOKEN")
    if token:
        # The outer legacy watcher may read this output after the child exits.
        def boundary(word):
            print(f"\n{token} {word}", file=sys.stderr, flush=True)

        boundary("begin")
        resources.callback(boundary, "end")
    return Issues(source, failures.confirmed, failures.limit)


def value(obj, field):
    return obj.get(field, {}).get('_value', '')


class Issues:
    def __init__(self, source, confirmed, limit):
        self.limit = limit
        self.source = source
        self.confirmed = confirmed
        self.tail = b''
        self.results = []
        self.pending = defaultdict(deque)
        self.first = 0
        self.messages = defaultdict(deque)
        self.streak = 0
        self.action = None

    def poll(self, final=False):
        # Bound each live poll. On exit drain the remaining snapshot, including
        # a final event whose terminating newline was lost.
        remaining = 1 << 20
        if final:
            remaining = os.fstat(self.source.fileno()).st_size - self.source.tell()
        while remaining > 0 or (final and self.tail):
            chunk = self.source.read(min(remaining, 65536))
            if not chunk:
                if not final or not self.tail:
                    break
                chunk = b"\n"
                remaining = 0
            remaining -= len(chunk)
            lines = (self.tail + chunk).split(b'\n')
            self.tail = lines.pop()
            for line in lines:
                if not any(item in line for item in (b'"testStarted"', b'"testFinished"', b'"issueEmitted"')):
                    continue
                try:
                    self.observe(json.loads(line))
                except (ValueError, KeyError, TypeError, AttributeError):
                    self.reset()
                if self.streak >= self.limit:
                    return True
        return False

    def reset(self):
        self.first = len(self.results)
        self.pending.clear()
        self.messages.clear()
        self.streak = 0

    def observe(self, event):
        name = value(event, 'name')
        if name not in ('testStarted', 'testFinished', 'issueEmitted'):
            return
        payload = event['structuredPayload']
        info = payload['resultInfo']
        action = value(info, 'actionIndex'), value(info, 'resultIndex')
        if action != self.action:
            self.reset()
            self.action = action
        if name == 'issueEmitted':
            if value(payload, 'severity') != 'testFailure':
                return
            issue = payload['issue']
            key = value(issue, 'testCaseName')
            if key:
                message = value(issue, 'message').strip().encode()
                self.messages[key].append(self.confirmed(message))
        elif name == 'testFinished':
            case = payload['test']
            key = value(case, 'identifier').replace('/', '.')
            status = value(case, 'testStatus')
            count = int(value(case, 'failureSummariesCount') or 0)
            if not key or count < 0:
                self.reset()
                return
            outcome = {"Failure": "failed", "Success": "passed"}.get(status, "skipped")
            position = len(self.results)
            self.results.append((key, outcome, False))
            if status == "Failure" and count:
                self.pending[key].append((position, count))
        else:
            return
        # A missing issue only leaves its own test unresolved. A late issue
        # completes a window at its original position, never in arrival order.
        while self.pending.get(key):
            position, count = self.pending[key][0]
            if len(self.messages[key]) < count:
                break
            self.pending[key].popleft()
            issues = [self.messages[key].popleft() for _ in range(count)]
            if not all(issues):
                continue
            self.results[position] = (key, "failed", True)
            start = max(self.first, position - self.limit + 1)
            stop = min(len(self.results), position + self.limit)
            for i in range(start, stop - self.limit + 1):
                if all(row[2] for row in self.results[i:i + self.limit]):
                    self.streak = self.limit
                    return
