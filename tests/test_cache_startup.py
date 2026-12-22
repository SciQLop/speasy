"""Several processes starting on the same cache folder must never lose each other's data."""
import multiprocessing
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

import pysciqlop_cache as sc

from speasy.core.cache import _noop_cache
from speasy.core.cache import cache as cache_mod
from speasy.core.cache.cache import Cache
from speasy.core.index.speasy_index import SpeasyIndex

GARBAGE = b"not a database" * 1000


def _failing_first(ctor, error):
    calls = []

    def wrapper(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise error
        return ctor(*args, **kwargs)

    return wrapper


def _start_and_store(root, barrier, name, results):
    barrier.wait()
    cache = Cache(root)
    cache.set(name, name)
    barrier.wait()
    results.put([cache.get(f"worker{i}") for i in range(barrier.parties)])


def _start_with_a_slow_clear(root, clearing):
    clear = sc.Cache.clear

    def slow_clear(store):
        clearing.set()
        time.sleep(1)
        clear(store)

    with mock.patch.object(sc.Cache, "clear", slow_clear):
        Cache(root)


class CacheStartup(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.path = os.path.join(self.root, "Cache")

    def _corrupt(self, path):
        os.makedirs(path)
        with open(os.path.join(path, "sciqlop-cache.db"), "wb") as f:
            f.write(GARBAGE)

    def _assert_healthy_cache_survives(self, error):
        other = Cache(self.root)
        other.set("key", "value")
        with mock.patch.object(cache_mod.sc, "Cache", _failing_first(sc.Cache, error)):
            with self.assertWarnsRegex(UserWarning, "speasy config set cache.path"):
                failing = Cache(self.root)
        self.assertIsInstance(failing._data, _noop_cache.Cache)
        other.set("after", "value")
        self.assertEqual(Cache(self.root).get("key"), "value")
        self.assertEqual(Cache(self.root).get("after"), "value")

    def test_a_busy_cache_is_not_deleted(self):
        self._assert_healthy_cache_survives(sc.Timeout("database is locked"))

    def test_a_cache_that_cannot_be_opened_is_not_deleted(self):
        self._assert_healthy_cache_survives(RuntimeError("Failed to open database: unable to open database file"))

    def test_a_failed_clear_of_an_old_cache_does_not_break_startup(self):
        Cache(self.root).version = "1.0"
        with mock.patch.object(sc.Cache, "clear", side_effect=PermissionError(13, "file in use")):
            with self.assertWarnsRegex(UserWarning, "file in use"):
                self.assertIsInstance(Cache(self.root)._data, _noop_cache.Cache)

    def test_clearing_an_old_cache_does_not_drop_what_another_process_just_stored(self):
        Cache(self.root).version = "1.0"
        ctx = multiprocessing.get_context("spawn")
        clearing = ctx.Event()
        first = ctx.Process(target=_start_with_a_slow_clear, args=(self.root, clearing))
        with mock.patch.dict(os.environ, SPEASY_SKIP_INIT_PROVIDERS="1"):
            first.start()
        self.assertTrue(clearing.wait(60))
        second = Cache(self.root)
        second.set("key", "value")
        first.join(60)
        self.assertEqual(first.exitcode, 0)
        self.assertEqual(second.get("key"), "value")

    def test_a_corrupted_cache_starts_again_empty(self):
        self._corrupt(self.path)
        cache = Cache(self.root)
        cache.set("key", "value")
        self.assertEqual(Cache(self.root).get("key"), "value")

    def test_opening_a_cache_that_another_thread_is_writing_to_does_not_freeze(self):
        """Runs in its own process: pysciqlop-cache 0.4.4 froze the whole interpreter."""
        code = ("import sys, threading, time, pysciqlop_cache as sc\n"
                "store, inside = sc.Cache(sys.argv[1]), threading.Event()\n"
                "def write():\n"
                "    with store.transact():\n"
                "        inside.set(); time.sleep(0.5); store['key'] = 'value'\n"
                "writer = threading.Thread(target=write); writer.start(); inside.wait()\n"
                "other = sc.Cache(sys.argv[1]); writer.join(); print(other['key'])\n")
        done = subprocess.run([sys.executable, "-c", code, self.path], capture_output=True, text=True, timeout=30)
        self.assertEqual(done.stdout.strip(), "value", done.stderr)

    def test_a_corrupted_index_is_left_alone_and_speasy_still_starts(self):
        self._corrupt(self.path)
        with mock.patch.dict(os.environ, SPEASY_INDEX_PATH=self.path):
            with self.assertWarnsRegex(UserWarning, "speasy config set index.path"):
                index = SpeasyIndex()
        self.assertEqual(index.get("module", "key", "default"), "default")

    def _start_workers(self):
        ctx = multiprocessing.get_context("spawn")
        barrier, results = ctx.Barrier(4), ctx.Queue()
        workers = [ctx.Process(target=_start_and_store, args=(self.root, barrier, f"worker{i}", results))
                   for i in range(4)]
        with mock.patch.dict(os.environ, SPEASY_SKIP_INIT_PROVIDERS="1"):
            for w in workers:
                w.start()
        seen = [results.get(timeout=120) for _ in workers]
        for w in workers:
            w.join(30)
        self.assertEqual(seen, [[f"worker{i}" for i in range(4)]] * 4)

    def test_processes_starting_on_a_new_cache_share_it(self):
        self._start_workers()

    def test_processes_starting_on_an_old_cache_share_it(self):
        Cache(self.root).version = "1.0"
        self._start_workers()


if __name__ == "__main__":
    unittest.main()
