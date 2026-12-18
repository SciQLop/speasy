#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Tests for `speasy.core.http` package."""

import unittest
import os
from unittest import mock
from ddt import ddt, data, unpack

import speasy.config as spz_config
from speasy.core.http import is_server_up

_HERE_ = os.path.dirname(os.path.abspath(__file__))


@ddt
class HttpTests(unittest.TestCase):
    def setUp(self):
        pass

    def tearDown(self):
        pass

    @data(
        ("http://somewhere-that-does-not-exist-404.com", False),
        ("https://hephaistos.lpp.polytechnique.fr", True),
        ("http://sciqlop.lpp.polytechnique.fr:8080/", False),
    )
    @unpack
    def test_is_up(self, url, expected):
        self.assertEqual(is_server_up(url), expected)

    def test_basic_http_auth(self):
        # https://authenticationtest.com/HTTPAuth/
        from urllib3.exceptions import MaxRetryError

        import netrc
        try:
            netrc_info = netrc.netrc()
        except FileNotFoundError:
            self.skipTest("Netrc file not found, skipping test")

        try:
            if netrc_info.authenticators("authenticationtest.com"):
                from speasy.core import http
                self.assertEqual(http.get("https://authenticationtest.com/HTTPAuth/").status_code, 200)
            else:
                self.skipTest("Netrc authenticator not available")
        except MaxRetryError:
            self.skipTest("SSL Error, likely due to broken certificate on server side or the server is down")


class TimeoutHandling(unittest.TestCase):
    def test_as_timeout_wraps_int_with_a_total_bound(self):
        from speasy.core.http import _as_timeout
        from urllib3.util.timeout import Timeout
        t = _as_timeout(60)
        self.assertIsInstance(t, Timeout)
        # total caps the whole attempt (wall-clock), not just per-phase
        self.assertEqual(t.total, 60)

    def test_as_timeout_passes_through_existing_timeout(self):
        from speasy.core.http import _as_timeout
        from urllib3.util.timeout import Timeout
        existing = Timeout(connect=5, read=10)
        self.assertIs(_as_timeout(existing), existing)


def _no_answer(url):
    from urllib3.exceptions import MaxRetryError, NewConnectionError
    return MaxRetryError(None, url, NewConnectionError(None, "Connection refused"))


class DownHostsAreRemembered(unittest.TestCase):
    """A host that does not answer costs a full timeout once, not once per request."""

    DEAD = "https://dead.example.org/data"

    def setUp(self):
        from speasy.core import http
        self.http = http
        http._down_hosts.clear()
        self.addCleanup(http._down_hosts.clear)
        self.now = 1000.
        patcher = mock.patch.object(http, "_now", side_effect=lambda: self.now)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _pool_failing_with(self, error):
        return mock.patch.object(self.http.get, "_verb", side_effect=error)

    def test_a_second_request_to_a_dead_host_is_not_sent(self):
        from urllib3.exceptions import MaxRetryError
        from speasy.core.exceptions import HostDown
        with self._pool_failing_with(_no_answer(self.DEAD)) as request:
            with self.assertRaises(MaxRetryError):
                self.http.get(self.DEAD)
            with self.assertRaisesRegex(HostDown, r"dead\.example\.org:443 did not answer.*retried after"):
                self.http.get("https://dead.example.org/other")
        self.assertEqual(request.call_count, 1)

    def test_a_skipped_request_is_a_connection_error(self):
        from speasy.core.exceptions import HostDown
        self.assertTrue(issubclass(HostDown, ConnectionError))

    def test_the_host_is_tried_again_after_the_delay(self):
        from urllib3.exceptions import MaxRetryError
        with self._pool_failing_with(_no_answer(self.DEAD)) as request:
            with self.assertRaises(MaxRetryError):
                self.http.get(self.DEAD)
            self.now += spz_config.core.host_down_retry_delay.get() + 1
            with self.assertRaises(MaxRetryError):
                self.http.get(self.DEAD)
        self.assertEqual(request.call_count, 2)

    def test_a_host_that_answers_again_is_forgotten(self):
        from urllib3.exceptions import MaxRetryError
        with self._pool_failing_with(_no_answer(self.DEAD)):
            with self.assertRaises(MaxRetryError):
                self.http.get(self.DEAD)
        self.now += spz_config.core.host_down_retry_delay.get() + 1
        with mock.patch.object(self.http.get, "_verb", return_value=mock.MagicMock(status=200)):
            self.http.get(self.DEAD)
        self.assertNotIn("dead.example.org:443", self.http._down_hosts)

    def test_another_port_of_the_same_host_is_still_requested(self):
        from urllib3.exceptions import MaxRetryError
        with self._pool_failing_with(_no_answer(self.DEAD)):
            with self.assertRaises(MaxRetryError):
                self.http.get("https://dead.example.org:8080/data")
        with mock.patch.object(self.http.get, "_verb", return_value=mock.MagicMock(status=200)) as request:
            self.http.get(self.DEAD)
        self.assertEqual(request.call_count, 1)

    def test_other_hosts_are_still_requested(self):
        from urllib3.exceptions import MaxRetryError
        with self._pool_failing_with(_no_answer(self.DEAD)):
            with self.assertRaises(MaxRetryError):
                self.http.get(self.DEAD)
        with mock.patch.object(self.http.get, "_verb", return_value=mock.MagicMock(status=200)) as request:
            self.http.get("https://alive.example.org/data")
        self.assertEqual(request.call_count, 1)

    def test_http_errors_do_not_mark_the_host_down(self):
        # the host answered, with an error status: retrying it is the existing, separate policy
        from urllib3.exceptions import MaxRetryError, ResponseError
        with self._pool_failing_with(MaxRetryError(None, self.DEAD, ResponseError("too many 503"))) as request:
            for _ in range(2):
                with self.assertRaises(MaxRetryError):
                    self.http.get(self.DEAD)
        self.assertEqual(request.call_count, 2)

    def test_urlopen_skips_a_dead_host_too(self):
        from speasy.core.exceptions import HostDown
        from urllib3.exceptions import MaxRetryError
        with mock.patch.object(self.http.pool, "urlopen", side_effect=_no_answer(self.DEAD)) as urlopen:
            with self.assertRaises(MaxRetryError):
                self.http.urlopen(self.DEAD)
            with self.assertRaises(HostDown):
                self.http.urlopen(self.DEAD)
        self.assertEqual(urlopen.call_count, 1)

    def test_is_server_up_answers_at_once_for_a_dead_host(self):
        with self._pool_failing_with(_no_answer(self.DEAD)):
            with self.assertRaises(Exception):
                self.http.get(self.DEAD)
        with mock.patch("socks.socksocket") as socket:
            self.assertFalse(self.http.is_server_up(self.DEAD))
        socket.assert_not_called()

    def test_is_server_up_marks_a_host_that_does_not_answer(self):
        with mock.patch("socks.socksocket", side_effect=OSError("refused")), mock.patch.object(self.http.time, "sleep"):
            self.assertFalse(self.http.is_server_up(self.DEAD))
        self.assertIn("dead.example.org:443", self.http._down_hosts)


if __name__ == '__main__':
    unittest.main()
