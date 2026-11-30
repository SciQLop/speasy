"""A fetch lock whose owner is dead (killed process) or that timed out is taken over by one waiter, which fetches the
data itself. A lock its owner released without data is not refetched."""
import os
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock
from datetime import datetime, timedelta, timezone

import numpy as np

from speasy.core import epoch_to_datetime64
from speasy.core.cache import Cache, CacheCall, Cacheable, UnversionedProviderCache
from speasy.core.cache._function_cache import make_key_from_args
from speasy.core.cache._providers_caches import _Cacheable
from speasy.core.cache import _request_locker
from speasy.core.cache._request_locker import PendingRequest
from speasy.core.datetime_range import DateTimeRange
from speasy.products.variable import DataContainer, SpeasyVariable, VariableTimeAxis

cache = Cache(tempfile.mkdtemp())
START = datetime(2017, 12, 1, 14, tzinfo=timezone.utc)
STOP = START + timedelta(minutes=20)
TIMED_OUT = timedelta(seconds=700)  # older than every deduplication timeout used here (600 s and 30 s)
FAST = 10  # seconds: much less than any timeout, so passing means nobody waited for one


def make_variable(start_time, stop_time):
    index = np.arange(start_time.timestamp(), stop_time.timestamp(), 60.)
    return SpeasyVariable(axes=[VariableTimeAxis(values=epoch_to_datetime64(index))],
                          values=DataContainer(values=index / 3600.))


def dead_thread_id() -> int:
    """The thread id of a process that has exited."""
    out = subprocess.run([sys.executable, "-c", "import threading; print(threading.get_native_id())"],
                         capture_output=True, text=True, check=True)
    return int(out.stdout)


def lock_owned_by(thread_id: int, age=timedelta(0)) -> PendingRequest:
    lock = PendingRequest()
    lock._pid = thread_id
    lock._start_time -= age
    return lock


def plant_fragment_locks(prefix, product, lock: PendingRequest) -> list:
    """Puts ``lock`` on every fragment a START-STOP request of ``product`` uses, as its owner would have."""
    fragments_of = _Cacheable(prefix, cache_instance=cache)
    _, fragments = fragments_of.fragment_list(product, DateTimeRange(START, STOP))
    keys = [fragments_of.entry_name(prefix, product, fragment.isoformat()) for fragment in fragments]
    for key in keys:
        cache.set(key, lock, expire=3600)
    return keys


def run_in_threads(call, count=1, timeout=FAST) -> list:
    """Runs ``call`` in ``count`` daemon threads at once: a waiter stuck on a lock fails the test instead of hanging
    the run."""
    results = [None] * count
    errors = []
    barrier = threading.Barrier(count)

    def target(i):
        try:
            barrier.wait()
            results[i] = call()
        except BaseException as e:  # reported below
            errors.append(e)

    threads = [threading.Thread(target=target, args=(i,), daemon=True) for i in range(count)]
    [t.start() for t in threads]
    [t.join(timeout) for t in threads]
    if any(t.is_alive() for t in threads):
        raise AssertionError(f"still waiting after {timeout} s")
    if errors:
        raise errors[0]
    return results


class Provider:
    def __init__(self):
        self.calls = 0
        self._lock = threading.Lock()

    def _count(self):
        with self._lock:
            self.calls += 1
        time.sleep(0.3)

    @Cacheable(prefix="deadlock_v", cache_instance=cache, version=lambda self, product: 0)
    def versioned(self, product, start_time, stop_time):
        self._count()
        return make_variable(start_time, stop_time)

    @UnversionedProviderCache(prefix="deadlock_u", cache_instance=cache)
    def unversioned(self, product, start_time, stop_time, if_newer_than=None):
        self._count()
        return make_variable(start_time, stop_time)


CACHES = {"versioned": "deadlock_v", "unversioned": "deadlock_u"}


# A dead owner is seen at once only where /proc tells whether a thread exists (Linux). Elsewhere its lock is taken over
# once it times out, which the timed-out tests below cover on every OS.
DEAD_OWNERS_SEEN = _request_locker._HOST is not None
LINUX_ONLY = "a dead owner is detected through /proc, on Linux only; elsewhere its lock is taken over once it " \
             "times out (the timed_out tests)"


def timed_out_lock() -> PendingRequest:
    """Never released and older than every timeout: dead on every OS, whatever /proc can tell."""
    return lock_owned_by(dead_thread_id(), TIMED_OUT)


class FragmentLockTakeover(unittest.TestCase):
    def setUp(self):
        self.provider = Provider()

    def _request(self, kind, product, waiters=1):
        get_data = getattr(self.provider, kind)
        return run_in_threads(lambda: get_data(product, START, STOP), count=waiters)

    @unittest.skipUnless(DEAD_OWNERS_SEEN, LINUX_ONLY)
    def test_a_lock_whose_owner_died_is_taken_over_without_waiting_the_timeout(self):
        for kind, prefix in CACHES.items():
            with self.subTest(kind):
                product = f"dead_owner_{kind}"
                plant_fragment_locks(prefix, product, lock_owned_by(dead_thread_id()))
                [result] = self._request(kind, product)
                self.assertIsNotNone(result)
                self.assertEqual(self.provider.calls, 1)
                self.provider.calls = 0

    def test_a_timed_out_lock_is_taken_over_instead_of_giving_no_data(self):
        for kind, prefix in CACHES.items():
            with self.subTest(kind):
                product = f"timed_out_{kind}"
                # Owned by this process's main thread: alive, but it never released the lock.
                plant_fragment_locks(prefix, product, lock_owned_by(threading.main_thread().native_id, TIMED_OUT))
                [result] = self._request(kind, product)
                self.assertIsNotNone(result)
                self.assertEqual(self.provider.calls, 1)
                self.provider.calls = 0

    def test_two_waiters_on_a_timed_out_lock_fetch_once(self):
        for kind, prefix in CACHES.items():
            with self.subTest(kind):
                product = f"two_waiters_{kind}"
                plant_fragment_locks(prefix, product, timed_out_lock())
                results = self._request(kind, product, waiters=2)
                self.assertTrue(all(r is not None for r in results))
                self.assertEqual(self.provider.calls, 1)
                self.provider.calls = 0

    def test_a_lock_released_without_data_is_not_refetched(self):
        for kind, prefix in CACHES.items():
            with self.subTest(kind):
                product = f"no_data_{kind}"
                keys = plant_fragment_locks(prefix, product,
                                            lock_owned_by(threading.main_thread().native_id))

                def owner_finds_no_data():
                    time.sleep(0.5)
                    for key in keys:
                        cache.drop(key)

                threading.Thread(target=owner_finds_no_data, daemon=True).start()
                [result] = self._request(kind, product)
                self.assertIsNone(result)
                self.assertEqual(self.provider.calls, 0)


class FunctionCacheLockTakeover(unittest.TestCase):
    """CacheCall waits on the request locker; two waiters on a dead lock used to both compute, after its timeout."""

    def _cached_with_lock(self, arg: str, lock: PendingRequest):
        """CacheCall-wrapped ``compute``, with ``lock`` on its entry for ``arg``. Each test uses its own ``arg``: the
        tests share the function, so a value cached by one would answer the other."""
        calls = []
        cache_call = CacheCall(cache_instance=cache, is_pure=True)

        def compute(x):
            calls.append(x)
            time.sleep(0.3)
            return f"value of {x}"

        cached = cache_call(compute)
        key = "request_locker::" + cache_call._cache_entry_prefix + "/" + make_key_from_args(arg)
        _request_locker._cache.set(key, lock, expire=3600)
        self.addCleanup(_request_locker._cache.drop, key)
        return cached, calls

    def test_two_waiters_on_a_timed_out_lock_compute_once(self):
        cached, calls = self._cached_with_lock("timed out", timed_out_lock())
        results = run_in_threads(lambda: cached("timed out"), count=2)
        self.assertEqual(results, ["value of timed out"] * 2)
        self.assertEqual(calls, ["timed out"])

    @unittest.skipUnless(DEAD_OWNERS_SEEN, LINUX_ONLY)
    def test_a_lock_whose_owner_died_is_taken_over_without_waiting_the_timeout(self):
        cached, calls = self._cached_with_lock("dead owner", lock_owned_by(dead_thread_id()))
        self.assertEqual(run_in_threads(lambda: cached("dead owner")), ["value of dead owner"])
        self.assertEqual(calls, ["dead owner"])


class DeadOwnerDetection(unittest.TestCase):
    def test_a_live_thread_of_another_process_is_not_dead(self):
        self.assertFalse(lock_owned_by(os.getppid()).owner_is_gone())

    def test_a_lock_from_an_old_speasy_without_owner_identity_is_never_judged_dead(self):
        lock = lock_owned_by(dead_thread_id())
        del lock._owner_host
        self.assertFalse(lock.owner_is_gone())

    def test_where_proc_cannot_tell_a_dead_owner_is_not_judged_gone(self):
        """What macOS, Windows and wasm do: the lock of a dead owner only dies by timing out."""
        with mock.patch.object(_request_locker, "_HOST", None):
            lock = lock_owned_by(dead_thread_id())
            self.assertFalse(lock.owner_is_gone())
            self.assertFalse(lock.is_dead(timeout=600))
            self.assertTrue(lock_owned_by(dead_thread_id(), TIMED_OUT).is_dead(timeout=600))


if __name__ == "__main__":
    unittest.main()
