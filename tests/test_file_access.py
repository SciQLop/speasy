#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Tests for `speasy.common` package."""
import os
import re
import unittest
import uuid
from datetime import datetime, timedelta

from ddt import ddt, data, unpack

from speasy.core import any_files
from speasy.core.any_files import any_loc_open, list_files
from speasy.core.cache import CacheItem, add_item, drop_item, get_item
from multiprocessing import get_context
from unittest import mock
from unittest.mock import patch, MagicMock

_HERE_ = os.path.dirname(os.path.abspath(__file__))


# multiprocessing.Barrier, not a hand-rolled counter. The previous version
# decremented a shared Value and spun until it hit zero, but `value.value -= 1`
# is a read-modify-write: Value's lock guards the getter and the setter
# separately, not the pair, so concurrent decrements lose updates. The counter
# then never reached zero, every participant spun forever, and the parent
# blocked in join() with them -- a 96-minute macOS job on #341 whose only trace
# was four orphan Python processes at cleanup. Measured: 8 processes x 3000
# unlocked decrements finished at 8174 instead of 0, all exiting cleanly.
#
# Barrier.wait() is atomic and bounded, so a participant that never arrives
# breaks the barrier for everyone with BrokenBarrierError instead of hanging.
_BARRIER_TIMEOUT = 60


def _open_file(url, barrier):
    barrier.wait(timeout=_BARRIER_TIMEOUT)
    any_loc_open(url, mode='r', cache_remote_files=True)


@ddt
class FileAccess(unittest.TestCase):
    def setUp(self):
        pass

    def tearDown(self):
        pass

    def test_simple_remote_txt_file(self):
        f = any_loc_open("http://sciqlop.lpp.polytechnique.fr/cache/", mode='r')
        self.assertIsNotNone(f)
        self.assertIn('<title>Speasy Cache Server</title>', f.read())

    def test_cached_remote_txt_file(self):
        drop_item("https://hephaistos.lpp.polytechnique.fr/data/jeandet/Vbias.html")
        start = datetime.now()
        f = any_loc_open("https://hephaistos.lpp.polytechnique.fr/data/jeandet/Vbias.html", mode='r',
                         cache_remote_files=True)
        mid = datetime.now()
        self.assertIn('<!DOCTYPE html>', f.read())
        f = any_loc_open("https://hephaistos.lpp.polytechnique.fr/data/jeandet/Vbias.html", mode='r',
                         cache_remote_files=True)
        stop = datetime.now()
        self.assertIn('<!DOCTYPE html>', f.read())
        self.assertIsNotNone(f)
        self.assertGreater(mid - start, stop - mid)

    def test_simple_remote_bin_file(self):
        f = any_loc_open("https://hephaistos.lpp.polytechnique.fr/data/LFR/SW/LFR-FSW/3.0.0.0/fsw", mode='rb')
        self.assertIsNotNone(f)
        self.assertEqual(b'\x7fELF', f.read(4))

    def test_simple_remote_bin_file_with_rewrite_rules(self):
        if 'SPEASY_CORE_HTTP_REWRITE_RULES' not in os.environ:
            self.skipTest("No rewrite rules defined")
        f = any_loc_open(
            "https://thisserver_does_not_exists.lpp.polytechnique.fr/pub/data/ace/mag/level_2_cdaweb/mfi_h0/2014/ac_h0_mfi_20141117_v06.cdf",
            mode='rb')
        self.assertIsNotNone(f)
        self.assertIn(b'NSSDC Common Data Format', f.read(100))

    def test_http_error_responses_raise_and_are_not_cached(self):
        # A transient 502 used to be stored in the cache as the file content,
        # permanently poisoning it: every later read handed the HTML error
        # page to the consumer (e.g. netCDF4 -> "Unknown file format").
        url = "https://test.invalid/some_file_behind_flaky_server.nc"
        drop_item(url)
        error_resp = MagicMock()
        error_resp.status = 502
        error_resp.bytes = b"<html>502 Bad Gateway</html>"
        error_resp.text = "<html>502 Bad Gateway</html>"
        error_resp.headers = {}
        with patch("speasy.core.any_files.http.urlopen", return_value=error_resp):
            with self.assertRaises(IOError):
                any_loc_open(url, mode='rb', cache_remote_files=True)
        self.assertIsNone(get_item(url), "HTTP error body must never be cached")

    def test_cached_remote_bin_file(self):
        drop_item("https://hephaistos.lpp.polytechnique.fr/data/LFR/SW/LFR-FSW/3.0.0.0/fsw")
        start = datetime.now()
        f = any_loc_open("https://hephaistos.lpp.polytechnique.fr/data/LFR/SW/LFR-FSW/3.0.0.0/fsw", mode='rb',
                         cache_remote_files=True)
        mid = datetime.now()
        self.assertEqual(b'\x7fELF', f.read(4))
        f = any_loc_open("https://hephaistos.lpp.polytechnique.fr/data/LFR/SW/LFR-FSW/3.0.0.0/fsw", mode='rb',
                         cache_remote_files=True)
        stop = datetime.now()
        self.assertEqual(b'\x7fELF', f.read(4))
        self.assertIsNotNone(f)
        self.assertGreater(mid - start, stop - mid)

    def test_remote_file_request_deduplication(self):
        url = "https://hephaistos.lpp.polytechnique.fr/data/jeandet/Vbias.html"
        drop_item(url)
        ctx = get_context('spawn')
        barrier = ctx.Barrier(5)  # 4 children + this process
        processes = [ctx.Process(target=_open_file, args=(url, barrier)) for _ in range(4)]
        try:
            for p in processes:
                p.start()
            _open_file(url, barrier)
        finally:
            for p in processes:
                p.join(timeout=_BARRIER_TIMEOUT + 30)
            survivors = [p for p in processes if p.is_alive()]
            for p in survivors:
                p.terminate()
                p.join(timeout=5)

        self.assertEqual([], survivors, f"{len(survivors)} child process(es) had to be killed")
        self.assertEqual([0] * 4, [p.exitcode for p in processes],
                         "a child did not reach the barrier or failed to open the file")

    @data(
        f"{_HERE_}/resources/obsdatatree.xml",
        f"file://{_HERE_}/resources/obsdatatree.xml"
    )
    def test_simple_local_txt_file(self, url):
        f = any_loc_open(url, mode='r')
        self.assertIsNotNone(f)
        self.assertIn('<dataCenter name="AMDA_Webservice"', f.read(100))

    def test_list_remote_files(self):
        flist = list_files(url='https://hephaistos.lpp.polytechnique.fr/data/', file_regex=re.compile(r'\w+\.webm'),
                           force_refresh=True)
        self.assertIn('plasmaSpeaker1.webm', flist)

    def test_list_remote_files_with_absolute_single_quoted_hrefs(self):
        listing = MagicMock(ok=True, text="<a href='/tests/L1/20121117/solo_L1_swa-pas-3d_20121117_V01.cdf'>x</a>"
                                          "<a href='/tests/L1/20121117/readme.txt'>y</a>")
        with patch("speasy.core.any_files.http.get", return_value=listing):
            flist = list_files(url='http://absolute-hrefs.invalid/tests/L1/20121117/', file_regex=r'.*\.cdf',
                               force_refresh=True)
        self.assertEqual(['solo_L1_swa-pas-3d_20121117_V01.cdf'], flist)

    def test_list_remote_files_with_rewrite_rules(self):
        if 'SPEASY_CORE_HTTP_REWRITE_RULES' not in os.environ:
            self.skipTest("No rewrite rules defined")
        flist = list_files(
            url='https://thisserver_does_not_exists.lpp.polytechnique.fr/pub/data/ace/mag/level_2_cdaweb/mfi_h0/2014/',
            file_regex=re.compile(r'.*\.cdf'))
        self.assertGreaterEqual(len(flist), 10)

    @data(
        f"{_HERE_}/resources/",
        f"file://{_HERE_}/resources/"
    )
    def test_list_local_files(self, url):
        flist = list_files(url=url, file_regex=re.compile(r'\w+\.(txt|xml)'))
        self.assertGreaterEqual(len(flist), 3)
        self.assertIn('obsdatatree.xml', flist)


def _mock_http_response(status=200, body=b"DATA", last_modified="Mon, 01 Jan 2024 00:00:00 GMT"):
    resp = MagicMock()
    resp.status = status
    resp.bytes = body
    resp.text = body.decode() if isinstance(body, bytes) else body
    resp.headers = {"last-modified": last_modified}
    return resp


class MaxAgeCaching(unittest.TestCase):
    """A master/skeleton CDF is fetched once per data file in a multi-file
    request (e.g. one per day of a week-long range) unless callers opt into
    a max_age grace period: within it the cache is trusted with zero network
    calls, and one HEAD check re-validates and resets the window once it
    elapses. Without max_age, every call still HEAD-checks (unchanged
    behaviour for the rest of any_loc_open's callers).
    """

    def setUp(self):
        self.url = "https://test.invalid/master.cdf"
        drop_item(self.url)

    def tearDown(self):
        drop_item(self.url)

    def test_without_max_age_head_checks_every_call(self):
        resp = _mock_http_response()
        with patch("speasy.core.any_files.http.urlopen", return_value=resp) as urlopen, \
             patch("speasy.core.any_files.http.head", return_value=resp) as head:
            for _ in range(3):
                any_loc_open(self.url, mode='rb', cache_remote_files=True)
        self.assertEqual(1, urlopen.call_count)
        self.assertEqual(2, head.call_count)

    def test_max_age_skips_revalidation_within_ttl(self):
        resp = _mock_http_response()
        with patch("speasy.core.any_files.http.urlopen", return_value=resp) as urlopen, \
             patch("speasy.core.any_files.http.head", return_value=resp) as head:
            for _ in range(3):
                any_loc_open(self.url, mode='rb', cache_remote_files=True, max_age=timedelta(days=7))
        self.assertEqual(1, urlopen.call_count)
        self.assertEqual(0, head.call_count)

    def test_max_age_revalidates_once_after_ttl_and_resets_window(self):
        resp = _mock_http_response()
        with patch("speasy.core.any_files.http.urlopen", return_value=resp), \
             patch("speasy.core.any_files.http.head", return_value=resp):
            any_loc_open(self.url, mode='rb', cache_remote_files=True, max_age=timedelta(days=7))

        entry = get_item(self.url)
        entry.created -= timedelta(days=8)
        add_item(key=self.url, item=entry)

        with patch("speasy.core.any_files.http.urlopen", return_value=resp) as urlopen, \
             patch("speasy.core.any_files.http.head", return_value=resp) as head:
            for _ in range(3):
                any_loc_open(self.url, mode='rb', cache_remote_files=True, max_age=timedelta(days=7))
        self.assertEqual(0, urlopen.call_count)
        self.assertEqual(1, head.call_count)

    def test_max_age_refetches_when_content_actually_changed(self):
        resp = _mock_http_response(last_modified="Mon, 01 Jan 2024 00:00:00 GMT")
        with patch("speasy.core.any_files.http.urlopen", return_value=resp), \
             patch("speasy.core.any_files.http.head", return_value=resp):
            any_loc_open(self.url, mode='rb', cache_remote_files=True, max_age=timedelta(days=7))

        entry = get_item(self.url)
        entry.created -= timedelta(days=8)
        add_item(key=self.url, item=entry)

        new_resp = _mock_http_response(body=b"NEW DATA", last_modified="Tue, 02 Jan 2024 00:00:00 GMT")
        with patch("speasy.core.any_files.http.urlopen", return_value=new_resp) as urlopen, \
             patch("speasy.core.any_files.http.head", return_value=new_resp) as head:
            f = any_loc_open(self.url, mode='rb', cache_remote_files=True, max_age=timedelta(days=7))
        self.assertEqual(1, urlopen.call_count)
        self.assertEqual(1, head.call_count)
        self.assertEqual(b"NEW DATA", f.read())


class TextAndBinaryModesShareTheCache(unittest.TestCase):
    CONTENT = "température\n".encode()

    def _read_both(self, modes, url):
        with mock.patch.object(any_files, "_download", return_value=(self.CONTENT, "v1")) as download, \
                mock.patch.object(any_files, "_last_modified", return_value="v1"):
            contents = [any_files.any_loc_open(url, mode=mode, cache_remote_files=True).read() for mode in modes]
        return contents, download.call_count

    def test_a_file_cached_in_one_mode_can_be_read_in_the_other(self):
        for modes in (("r", "rb"), ("rb", "r")):
            with self.subTest(modes):
                url = f"https://example.invalid/{uuid.uuid4()}"
                self.addCleanup(drop_item, url)
                contents, downloads = self._read_both(modes, url)
                self.assertEqual([self.CONTENT if "b" in mode else self.CONTENT.decode() for mode in modes], contents)
                self.assertEqual(downloads, 1)

    def test_text_cached_by_an_older_version_can_be_read_as_binary(self):
        url = f"https://example.invalid/{uuid.uuid4()}"
        self.addCleanup(drop_item, url)
        add_item(url, CacheItem(self.CONTENT.decode(), "v1"))
        self.assertEqual(([self.CONTENT, self.CONTENT.decode()], 0), self._read_both(("rb", "r"), url))


if __name__ == '__main__':
    try:
        from pytest_cov.embed import cleanup_on_sigterm
    except ImportError:
        pass
    else:
        cleanup_on_sigterm()
    unittest.main()
