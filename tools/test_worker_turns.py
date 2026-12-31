import os
import selectors
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import check_workers as pool


class Turns(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        home = stack.enter_context(tempfile.TemporaryDirectory())
        stack.enter_context(patch.dict(os.environ, HOME=home))
        stack.enter_context(patch.object(pool, "capacity", return_value=2))
        self.queue = Path(home) / ".cache/CodingStandards/waiting"
        self.deadline = threading.Event()
        guard = threading.Timer(15, self.deadline.set)
        guard.start()
        self.addCleanup(guard.cancel)

    def await_count(self, count):
        while len(list(self.queue.glob("*.wait"))) != count:
            self.assertFalse(self.deadline.wait(0.01), "queue did not settle")

    def test_waiter_precedes_repeated_requests(self):
        # A separate process joins while both slots are busy.
        code = """
import check_workers as pool
from pathlib import Path
pool.capacity = lambda: 2
class Waiting:
    def is_set(self): return False
    def wait(self, delay):
        import time
        print("waiting", flush=True)
        time.sleep(delay)
with pool.worker(Waiting()):
    (Path.home() / "granted").touch()
"""
        with pool.worker(), ExitStack() as held:
            held.enter_context(pool.worker())
            child = subprocess.Popen([sys.executable, "-B", "-c", code],
                                     cwd=Path(pool.__file__).parent, stdout=subprocess.PIPE, text=True)
            try:
                with selectors.DefaultSelector() as selector:
                    selector.register(child.stdout, selectors.EVENT_READ)
                    self.assertTrue(selector.select(10))
                self.assertEqual(child.stdout.readline().strip(), "waiting")
                held.close()
                deadline = threading.Event()
                guard = threading.Timer(10, deadline.set)
                guard.start()
                try:
                    with pool.worker(deadline) as granted:
                        self.assertIsNotNone(granted)
                        self.assertTrue((Path.home() / "granted").exists(),
                                        "a later request passed the waiting process")
                finally:
                    guard.cancel()
            finally:
                if child.poll() is None:
                    child.kill()
                child.wait(timeout=10)
                child.stdout.close()

    def test_cancelled_wait_and_release_on_failure(self):
        stop = threading.Event()
        stopped = []
        def wait():
            with pool.worker(stop) as slot:
                stopped.append(slot)
        with pool.worker(), pool.worker():
            thread = threading.Thread(target=wait, daemon=True)
            thread.start()
            self.await_count(1)
            stop.set()
            self.await_count(0)
            thread.join(5)
            self.assertEqual(stopped, [None])
        with self.assertRaises(RuntimeError), pool.worker():
            raise RuntimeError("interrupted")
        with pool.worker(self.deadline) as first, pool.worker(self.deadline) as second:
            self.assertNotEqual(first.name, second.name)
            with patch.dict(os.environ, STANDARDS_PROBE_FD=str(first.fileno())):
                self.assertTrue(pool.inherited())

    def test_stalled_registration_cannot_block_free_slots(self):
        self.queue.mkdir(parents=True)
        stop = threading.Event()
        guard = threading.Timer(2, stop.set)
        guard.start()
        try:
            with (self.queue / "register").open("a") as paused:
                self.assertTrue(pool.acquire(paused))
                with pool.worker(stop) as first, pool.worker(stop) as second:
                    self.assertIsNotNone(first)
                    self.assertIsNotNone(second)
        finally:
            guard.cancel()
        self.await_count(0)

    def test_pause_before_publication_leaves_both_places_available(self):
        paused = threading.Event()
        resume = threading.Event()
        granted = threading.Event()
        original = Path.rename

        def publish(path, destination):
            if threading.current_thread() is first:
                paused.set()
                if not resume.wait(5):
                    raise TimeoutError("registration stalled")
            return original(path, destination)

        def register():
            with pool.worker(self.deadline) as place:
                if place is not None:
                    granted.set()

        first = threading.Thread(target=register, daemon=True)
        with patch.object(Path, "rename", publish):
            first.start()
            try:
                self.assertTrue(paused.wait(2))
                self.await_count(0)
                with pool.worker(self.deadline) as one, pool.worker(self.deadline) as two:
                    self.assertIsNotNone(one)
                    self.assertIsNotNone(two)
                    self.assertFalse(granted.is_set())
            finally:
                resume.set()
                first.join(3)
        self.assertTrue(granted.is_set())
        self.await_count(0)
        self.assertEqual(list(self.queue.glob(".joining-*")), [])

    def test_dead_waiter_and_ticket_from_before_restart(self):
        with pool.worker(), pool.worker():
            child = subprocess.Popen([sys.executable, "-B", "-c",
                "import check_workers as pool; pool.capacity=lambda:2; "
                "pool.worker().__enter__()"], cwd=Path(pool.__file__).parent)
            try:
                self.await_count(1)
            finally:
                child.kill()
                child.wait(timeout=10)
        (self.queue / ("9"*20 + "-1.wait")).touch()
        with pool.worker(self.deadline) as slot:
            self.assertIsNotNone(slot)
            self.await_count(0)

    def test_older_copy_uses_the_same_places(self):
        import fcntl
        slots = Path.home() / ".cache/CodingStandards/checks"
        slots.mkdir(parents=True)
        with (slots / "0").open("a") as old:
            fcntl.flock(old, fcntl.LOCK_EX)
            with pool.worker(self.deadline) as other:
                self.assertEqual(Path(other.name), slots / "1")
                with (slots / "1").open("a") as probe, self.assertRaises(BlockingIOError):
                    fcntl.flock(probe, fcntl.LOCK_EX | fcntl.LOCK_NB)

    def test_idle_first_waiter_reserves_only_one_place(self):
        # A registered process can pause before asking for a slot.
        with pool.waiting(self.queue, self.deadline):
            stop = threading.Event()
            guard = threading.Timer(1, stop.set)
            guard.start()
            try:
                with pool.worker(stop) as slot:
                    self.assertIsNotNone(slot)
            finally:
                guard.cancel()

    def test_stalled_batch_yields_free_places_and_resumes_in_order(self):
        with pool.waiting(self.queue, self.deadline) as first, \
                pool.waiting(self.queue, self.deadline) as second, ExitStack() as stack:
            slots = [stack.enter_context((self.queue / str(i)).open("a")) for i in range(2)]
            with pool.waiting(self.queue, self.deadline) as later:
                seen = {}
                with patch.object(time, "monotonic", return_value=0):
                    self.assertIsNone(pool.available_slot(later, slots, seen))
                with patch.object(time, "monotonic", return_value=pool.QUIET + 1):
                    self.assertIs(pool.available_slot(later, slots, seen), slots[0])
                    # The next poll from the oldest waiter restores its reservation.
                    pool.fcntl.flock(slots[0], pool.fcntl.LOCK_UN)
                    os.utime(first, ns=(1, 1))
                    self.assertIs(pool.available_slot(later, slots, seen), slots[1])
                    pool.fcntl.flock(slots[1], pool.fcntl.LOCK_UN)
                    self.assertIs(pool.available_slot(first, slots, {}), slots[0])
                    pool.fcntl.flock(slots[0], pool.fcntl.LOCK_UN)
                    self.assertIs(pool.available_slot(second, slots, {}), slots[1])

    def test_two_live_waiters_resume_after_other_work_uses_their_idle_places(self):
        resume = [threading.Event(), threading.Event()]
        checked_again = threading.Event()
        sleeping = [threading.Event(), threading.Event()]
        finished = []
        deadline = self.deadline

        class Suspended:
            def __init__(self, index):
                self.index = index

            def is_set(self):
                return deadline.is_set()

            def wait(self, delay):
                if sleeping[self.index].is_set() and self.index == 1:
                    checked_again.set()
                sleeping[self.index].set()
                if not resume[self.index].wait(10):
                    deadline.set()
                deadline.wait(delay)

        def wait(index):
            with pool.worker(Suspended(index)) as slot:
                if slot is not None:
                    finished.append(index)

        threads = [threading.Thread(target=wait, args=(i,), daemon=True) for i in range(2)]
        try:
            with ExitStack() as held:
                for _ in threads:
                    held.enter_context(pool.worker(deadline))
                for i, thread in enumerate(threads):
                    thread.start()
                    self.assertTrue(sleeping[i].wait(3))
                self.await_count(2)
            # Both slots are free, but both older callers are still registered.
            with pool.worker(deadline) as active:
                self.assertIsNotNone(active)
                self.assertFalse(finished)
                # Give the later waiter the first poll after both were suspended.
                resume[1].set()
                self.assertTrue(checked_again.wait(2), finished)
                resume[0].set()
                for thread in threads:
                    thread.join(3)
                    self.assertFalse(thread.is_alive())
                self.assertEqual(finished, [0, 1])
                self.await_count(0)
        finally:
            for event in resume:
                event.set()
            for thread in threads:
                if thread.is_alive():
                    thread.join(3)

    def test_front_cancellation_advances_next_waiter(self):
        self.check_cancellation(0, [1, 2])

    def test_middle_cancellation_keeps_neighbours_in_order(self):
        self.check_cancellation(1, [0, 2])

    def test_tail_cancellation_keeps_earlier_waiters(self):
        self.check_cancellation(2, [0, 1])

    def check_cancellation(self, cancelled, expected):
        skipped = []
        order = []
        stops = [threading.Event() for _ in range(3)]

        def wait(index):
            with pool.worker(stops[index]) as slot:
                if slot is None:
                    skipped.append(index)
                else:
                    order.append(index)

        threads = [threading.Thread(target=wait, args=(i,), daemon=True) for i in range(3)]
        try:
            with pool.worker(self.deadline), ExitStack() as held:
                held.enter_context(pool.worker(self.deadline))
                for i, thread in enumerate(threads):
                    thread.start()
                    self.await_count(i + 1)
                stops[cancelled].set()
                threads[cancelled].join(3)
                self.assertFalse(threads[cancelled].is_alive())
                self.assertEqual(skipped, [cancelled])
                self.await_count(2)
                self.assertEqual(order, [])
                # Release only one place. Whoever gets it must pass it to the last waiter.
                held.close()
                for thread in threads:
                    thread.join(3)
                    self.assertFalse(thread.is_alive())
                self.assertEqual(order, expected)
                self.await_count(0)
        finally:
            for stop in stops:
                stop.set()
            for thread in threads:
                if thread.is_alive():
                    thread.join(3)
