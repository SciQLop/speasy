"""A fetch lock belongs to the thread that took it: that thread always releases it when it stops, and never touches
the lock or the data of whoever came after."""
import shutil
import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

import numpy as np
from ddt import data, ddt, unpack

from speasy.core.cache import Cacheable, UnversionedProviderCache
from speasy.core.cache import _request_locker
from speasy.core.cache._request_locker import PendingRequest, request_locker
from speasy.core.cache.cache import Cache, CacheItem, add_or_get
from speasy.products import DataContainer, SpeasyVariable, VariableTimeAxis

START = datetime(2020, 1, 1, tzinfo=timezone.utc)
BOTH_CACHES = (Cacheable, UnversionedProviderCache)
ALREADY_EXPIRED = timedelta(seconds=-1)  # a tiny positive one is shorter than a tick of Windows' clock


def _hour(h):
    return START + timedelta(hours=h)


def _variable(start_time, stop_time, value=1.):
    time_axis = np.arange(np.datetime64(start_time.replace(tzinfo=None), 'ns'),
                          np.datetime64(stop_time.replace(tzinfo=None), 'ns'), np.timedelta64(10, 'm'))
    return SpeasyVariable(axes=[VariableTimeAxis(values=time_axis)],
                          values=DataContainer(values=np.full((len(time_axis), 1), value)), columns=["x"])


def _in_thread(function):
    result = []
    thread = threading.Thread(target=lambda: result.append(function()))
    thread.start()
    thread.join(30)
    return result[0]


class _TemporaryCache(unittest.TestCase):
    def setUp(self):
        root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, root, ignore_errors=True)
        self.cache = Cache(root)

    def _entries(self):
        return [self.cache.get(key) for key in self.cache.keys() if key.startswith("prefix/")]

    def _locks(self):
        return [entry for entry in self._entries() if isinstance(entry, PendingRequest) and not entry.has_timed_out(600)]

    def _cached(self, decorator, get_data, **options):
        def method(provider, product, start_time, stop_time, **kwargs):
            return get_data(start_time, stop_time)

        cached = decorator("prefix", cache_instance=self.cache, fragment_hours=lambda x: 1, cache_margins=1,
                           **options)(method)
        return lambda start, stop, **kwargs: cached(None, "product", _hour(start), _hour(stop), **kwargs)


def _raise(error):
    raise error


@ddt
class LocksAreReleased(_TemporaryCache):
    @data(*[(decorator, error) for decorator in BOTH_CACHES for error in (ValueError, KeyboardInterrupt)])
    @unpack
    def test_a_failed_or_interrupted_request_releases_all_its_locks(self, decorator, error):
        self._cached(decorator, _variable)(3, 4)  # splits the next request in two downloads
        failing = self._cached(decorator, lambda *_: _raise(error()))
        with self.assertRaises(error):
            failing(0, 8)
        self.assertEqual(self._locks(), [])
        self.assertEqual(len([entry for entry in self._entries() if isinstance(entry, CacheItem)]), 1)

    @data(ValueError, KeyboardInterrupt)
    def test_outdated_data_is_put_back_after_a_failure(self, error):
        self._cached(UnversionedProviderCache, _variable, cache_retention=ALREADY_EXPIRED)(0, 2)
        failing = self._cached(UnversionedProviderCache, lambda *_: _raise(error()))
        with self.assertRaises(error):
            failing(0, 8)
        self.assertEqual(self._locks(), [])
        self.assertEqual(len([entry for entry in self._entries() if isinstance(entry, CacheItem)]), 2)

    @data(*BOTH_CACHES)
    def test_an_interrupted_wait_releases_the_locks_it_took_over(self, decorator):
        get = self._cached(decorator, _variable)
        with mock.patch.object(decorator, "_retrieve_concurrently_requested_fragments" if decorator is Cacheable
                               else "_wait_for_others", side_effect=KeyboardInterrupt), \
                mock.patch.object(decorator, "_fetch_fragment_groups" if decorator is Cacheable else "_fetch_groups",
                                  return_value=[]), \
                self.assertRaises(KeyboardInterrupt):
            get(0, 3)
        self.assertEqual(self._locks(), [])


@ddt
class LateOwner(_TemporaryCache):
    """The owner is so slow that another thread took its lock over."""

    def _request_overtaken_by(self, decorator, overtaking, outcome):
        def slow(start_time, stop_time):
            for key in [key for key in self.cache.keys() if key.startswith("prefix/")]:
                self.cache.set(key, overtaking)
            return outcome()

        return self._cached(decorator, slow)

    @data(*[(decorator, outcome) for decorator in BOTH_CACHES
            for outcome in (lambda: None, lambda: _raise(ValueError()))])
    @unpack
    def test_a_late_end_without_data_keeps_the_new_owner_s_lock(self, decorator, outcome):
        new_lock = _in_thread(PendingRequest)
        try:
            self._request_overtaken_by(decorator, new_lock, outcome)(0, 1)
        except ValueError:
            pass
        self.assertEqual([lock.pid for lock in self._locks()], [new_lock.pid])

    @data(*BOTH_CACHES)
    def test_a_late_failure_keeps_the_new_owner_s_data(self, decorator):
        failing = self._request_overtaken_by(decorator, CacheItem("new", "1.0.0"), lambda: _raise(ValueError()))
        with self.assertRaises(ValueError):
            failing(0, 1)
        self.assertEqual([entry.data for entry in self._entries()], ["new"])

    def test_a_late_failure_doesn_t_replace_new_data_by_the_outdated_one(self):
        self._cached(UnversionedProviderCache, _variable, cache_retention=ALREADY_EXPIRED)(0, 1)
        failing = self._request_overtaken_by(UnversionedProviderCache, CacheItem("new", "1.0.0"),
                                             lambda: _raise(ValueError()))
        with self.assertRaises(ValueError):
            failing(0, 1)
        self.assertEqual([entry.data for entry in self._entries()], ["new"])

    @data(*BOTH_CACHES)
    def test_a_late_success_returns_its_data_but_keeps_the_newer_one(self, decorator):
        late = self._request_overtaken_by(decorator, CacheItem("new", "1.0.0"),
                                          lambda: _variable(_hour(0), _hour(1), 5.))(0, 1)
        self.assertEqual(late.values[0, 0], 5.)
        self.assertEqual([entry.data for entry in self._entries()], ["new"])

    @data(*BOTH_CACHES)
    def test_a_late_success_leaves_the_lock_of_the_new_owner(self, decorator):
        new_lock = _in_thread(PendingRequest)
        self._request_overtaken_by(decorator, new_lock, lambda: _variable(_hour(0), _hour(1)))(0, 1)
        self.assertEqual([lock.pid for lock in self._locks()], [new_lock.pid])

    def test_request_locker_keeps_the_new_owner_s_lock(self):
        new_lock = _in_thread(PendingRequest)
        new_lock._start_time -= timedelta(hours=1)
        with mock.patch.object(_request_locker, "_cache", self.cache):
            with request_locker("key"):
                self.cache.set("request_locker::key", new_lock)
            self.assertTrue(new_lock.is_same_lock(self.cache.get("request_locker::key")))


@ddt
class OwnerFails(_TemporaryCache):
    """A caller waiting for a fragment must not take the owner's failure for "no data"."""

    def _wait_for_a_failing_owner(self, decorator, waiter_range):
        started, release, waiting = threading.Event(), threading.Event(), threading.Event()

        def failing(start_time, stop_time):
            started.set()
            release.wait(10)
            raise ValueError()

        def owner():
            with self.assertRaises(ValueError):
                self._cached(decorator, failing)(0, 8)

        def waiter():
            waiting.set()
            return self._cached(decorator, _variable)(*waiter_range)

        self._cached(decorator, _variable)(3, 4)  # splits the owner's request in two downloads
        results = []
        threads = [threading.Thread(target=owner), threading.Thread(target=lambda: results.append(waiter()))]
        threads[0].start()
        self.assertTrue(started.wait(10))
        threads[1].start()
        waiting.wait(10)
        threads[1].join(.3)
        release.set()
        for thread in threads:
            thread.join(20)
        return results[0]

    @data(*[(decorator, hours) for decorator in BOTH_CACHES for hours in ((0, 3), (4, 8), (0, 8))])
    @unpack
    def test_the_waiter_gets_all_its_data(self, decorator, hours):
        result = self._wait_for_a_failing_owner(decorator, hours)
        self.assertIsNotNone(result)
        self.assertEqual(len(result), 6 * (hours[1] - hours[0]))


class Ownership(_TemporaryCache):
    def test_the_same_thread_id_on_another_host_is_another_thread(self):
        lock = PendingRequest()
        self.assertTrue(lock.is_from_current_thread)
        lock._owner_host = ("another container", 1)
        self.assertFalse(lock.is_from_current_thread)

    def test_only_one_of_two_threads_gets_the_lock_when_its_owner_leaves(self):
        # First add fails on X's lock, X leaves, the other thread takes the lock, then this one goes on.
        self.cache.set("key", PendingRequest())
        get, others = Cache.get, []

        def x_leaves_and_another_thread_comes(cache, key, *args):
            with mock.patch.object(Cache, "get", get):
                cache.drop(key)
                entry = cache.get(key, *args)
                others.append(_in_thread(lambda: add_or_get(cache, key, PendingRequest())))
            return entry

        with mock.patch.object(Cache, "get", side_effect=x_leaves_and_another_thread_comes, autospec=True) as patched:
            patched.side_effect = lambda *args: (x_leaves_and_another_thread_comes(*args) if not others
                                                 else get(*args))
            mine = add_or_get(self.cache, "key", PendingRequest())
        self.assertEqual(mine.pid, others[0].pid)
        self.assertTrue(mine.is_same_lock(self.cache.get("key")))

    def test_two_threads_never_own_the_same_key(self):
        inside, together, stop_at = [], [], time.monotonic() + 3

        def compete():
            while time.monotonic() < stop_at:
                mine = PendingRequest()
                if add_or_get(self.cache, "key", mine).is_same_lock(mine):
                    inside.append(1)
                    if len(inside) > 1:
                        together.append(1)
                    time.sleep(.0002)
                    inside.pop()
                    self.cache.drop("key")

        threads = [threading.Thread(target=compete) for _ in range(6)]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(30)
        self.assertEqual(together, [])


del _TemporaryCache

if __name__ == "__main__":
    unittest.main()
