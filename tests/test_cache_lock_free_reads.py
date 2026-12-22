"""Reading cached data must not take the cache's write lock: one slow reader would block every other process."""
import multiprocessing
import os
import shutil
import tempfile
import threading
import time
import unittest
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from unittest import mock

import numpy as np
from ddt import data, ddt

from speasy.core.cache import Cacheable, UnversionedProviderCache
from speasy.core.cache import _providers_caches
from speasy.core.cache.cache import Cache
from speasy.products import DataContainer, SpeasyVariable, VariableTimeAxis

START = datetime(2020, 1, 1, tzinfo=timezone.utc)
VALUE_SIZE = 200_000  # large enough to be stored in its own file


def _hour(h):
    return START + timedelta(hours=h)


def _variable(start_time, stop_time):
    time_axis = np.arange(np.datetime64(start_time.replace(tzinfo=None), 'ns'),
                          np.datetime64(stop_time.replace(tzinfo=None), 'ns'), np.timedelta64(1, 'm'))
    return SpeasyVariable(axes=[VariableTimeAxis(values=time_axis)],
                          values=DataContainer(values=np.ones((len(time_axis), 1))), columns=["x"])


def _hold_the_write_lock(root, held, release):
    with Cache(root).transact():
        held.set()
        release.wait(60)


def _replace_forever(root, started, stop):
    cache = Cache(root)
    i = 0
    while not stop.is_set():
        cache.set("key", bytes([i % 256]) * VALUE_SIZE)
        started.set()
        i += 1


class _LockFreeReads(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.cache = Cache(self.root)
        self.requested = []

    @contextmanager
    def _other_process(self, target):
        ctx = multiprocessing.get_context("spawn")
        ready, stop = ctx.Event(), ctx.Event()
        process = ctx.Process(target=target, args=(self.root, ready, stop))
        with mock.patch.dict(os.environ, SPEASY_SKIP_INIT_PROVIDERS="1"):
            process.start()
        try:
            self.assertTrue(ready.wait(60))
            yield
        finally:
            stop.set()
            process.join(60)

    def _provider(self, decorator):
        def get_data(provider, product, start_time, stop_time, **kwargs):
            self.requested.append((start_time, stop_time))
            return _variable(start_time, stop_time)

        cached = decorator("prefix", cache_instance=self.cache, fragment_hours=lambda x: 1, cache_margins=1)(get_data)
        return lambda start, stop, **kwargs: cached(None, "product", _hour(start), _hour(stop), **kwargs)


class ReplacedEntries(_LockFreeReads):
    def test_an_entry_never_looks_missing_while_another_process_replaces_it(self):
        with self._other_process(_replace_forever):
            deadline = time.monotonic() + 3
            while time.monotonic() < deadline:
                value = self.cache.get("key")
                self.assertIsNotNone(value)
                self.assertEqual(value, value[:1] * VALUE_SIZE)


@ddt
class ProviderCaches(_LockFreeReads):
    @data(Cacheable, UnversionedProviderCache)
    def test_cached_data_is_served_while_another_process_holds_the_write_lock(self, decorator):
        get = self._provider(decorator)
        get(0, 6)
        result = []
        with self._other_process(_hold_the_write_lock):
            reader = threading.Thread(target=lambda: result.append(get(0, 6)), daemon=True)
            reader.start()
            reader.join(10)
            served_under_lock = len(result) == 1
        reader.join(60)
        self.assertTrue(served_under_lock)
        self.assertEqual(len(result[0]), 6 * 60)
        self.assertEqual(len(self.requested), 1)

    @data(Cacheable, UnversionedProviderCache)
    def test_cached_fragments_are_loaded_outside_of_the_transaction(self, decorator):
        get = self._provider(decorator)
        get(0, 3)
        in_transaction, loads = [], []
        transact, from_dictionary = Cache.transact, _providers_caches.from_dictionary

        @contextmanager
        def tracked_transact(cache, key=None):
            with transact(cache, key):
                in_transaction.append(True)
                yield
                in_transaction.pop()

        def tracked_load(*args):
            loads.append(bool(in_transaction))
            return from_dictionary(*args)

        with mock.patch.object(Cache, "transact", tracked_transact), \
                mock.patch.object(_providers_caches, "from_dictionary", tracked_load):
            self.assertEqual(len(get(0, 6)), 6 * 60)
        self.assertEqual(loads, [False] * 3)
        self.assertEqual(self.requested[1:], [(_hour(3), _hour(6))])

    @data(Cacheable, UnversionedProviderCache)
    def test_data_written_just_before_the_lock_is_not_fetched_again(self, decorator):
        get = self._provider(decorator)
        transact = Cache.transact

        @contextmanager
        def beaten_by_another_worker(cache, key=None):
            with mock.patch.object(Cache, "transact", transact):
                get(0, 6)
            with transact(cache, key):
                yield

        with mock.patch.object(Cache, "transact", beaten_by_another_worker):
            self.assertEqual(len(get(0, 6)), 6 * 60)
        self.assertEqual(len(self.requested), 1)

    @data(Cacheable, UnversionedProviderCache)
    def test_a_forced_refresh_still_fetches_cached_data(self, decorator):
        get = self._provider(decorator)
        get(0, 6)
        get(0, 6, force_refresh=True)
        self.assertEqual(self.requested, [(_hour(0), _hour(6))] * 2)


del _LockFreeReads

if __name__ == "__main__":
    unittest.main()
