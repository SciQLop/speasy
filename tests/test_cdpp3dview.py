#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Tests for `cdpp3dview` package."""
import unittest
from datetime import datetime, timezone

import numpy as np
from ddt import data, ddt

import speasy as spz
from speasy.core.inventory.indexes import ParameterIndex, SpeasyIndex
from speasy.data_providers import cdpp3dview

GEOTAIL_SAMPLINGS = [
    {
        "product": "GEOTAIL",
        "start_time": datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc),
        "sampling": "60",
    },
    {
        "product": "GEOTAIL",
        "start_time": datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc),
        "sampling": "600",
    },
]

GEOTAIL_FRAMES = [
    {
        "product": "GEOTAIL",
        "start_time": datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc),
        "coordinate_frame": f,
    } for f in ["J2000", "ECLIPJ2000", "HEE", "HEEQ", "HCI", "IAU_SUN", "GSE", "GSM", "SM", "IAU_EARTH", ]
]


SOME_PRODUCTS = [
    {
        # 3DView answered HTTP 400 for JUICE until V2.26
        "product": "JUICE",
        "start_time": datetime(2026, 9, 1, 0, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(2026, 9, 1, 2, 0, 0, tzinfo=timezone.utc)
    },
    {
        "product": "GEOTAIL",
        "start_time": datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc)
    },
    {
        "product": "WIND",
        "start_time": datetime(1994, 11, 17, 0, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1994, 11, 18, 0, 12, 0, tzinfo=timezone.utc),
    },
    {
        "product": "SOHO",
        "start_time": datetime(1995, 12, 3, 0, 12, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1995, 12, 4, 0, 0, 30, tzinfo=timezone.utc),
    },
    {
        "product": "Pioneer10",
        "start_time": datetime(1972, 3, 5, 12, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1972, 3, 6, 0, 0, 0, tzinfo=timezone.utc),
    },
    {
        "product": "Pioneer11",
        "start_time": datetime(1973, 4, 8, 12, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1973, 4, 9, 0, 0, 0, tzinfo=timezone.utc),
    },
    {
        "product": "Voyager_1",
        "start_time": datetime(1977, 9, 5, 13, 59, 25, tzinfo=timezone.utc),
        "stop_time": datetime(1977, 9, 6, 0, 0, 0, tzinfo=timezone.utc),
    },
    {
        "product": "Galileo",
        "start_time": datetime(1989, 10, 19, 1, 29, 33, tzinfo=timezone.utc),
        "stop_time": datetime(1989, 11, 22, 4, 34, 38, tzinfo=timezone.utc),
    },
    {
        "product": "Cassini",
        "start_time": datetime(1997, 10, 15, 10, 0, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1997, 11, 16, 10, 30, 0, tzinfo=timezone.utc),
    },
    {
        "product": "ACE",
        "start_time": datetime(1997, 8, 26, 17, 48, 0, tzinfo=timezone.utc),
        "stop_time": datetime(1997, 8, 27, 17, 49, 0, tzinfo=timezone.utc),
    },
    {
        "product": "CLUSTER1",
        "start_time": datetime(2000, 8, 22, 0, 18, 30, tzinfo=timezone.utc),
        "stop_time": datetime(2000, 8, 23, 0, 0, 30, tzinfo=timezone.utc),
    },
    {
        "product": "Swarm-A",
        "start_time": datetime(2020, 8, 22, 0, 18, 30, tzinfo=timezone.utc),
        "stop_time": datetime(2020, 8, 23, 0, 0, 30, tzinfo=timezone.utc),
    }

]


@unittest.skipIf(spz.config.core.disabled_providers.get().intersection({'cdpp3dview', '3DView'}), "cdpp3dview provider not available")
@ddt
class Cdpp3dViewTest(unittest.TestCase):

    def _assert_get_data_not_empty(self, kw):
        result = spz.cdpp3dview.get_data(
            **kw,
            disable_cache=True,
            disable_proxy=True,
        )
        self.assertIsNotNone(result)
        self.assertGreater(len(result), 0)

    @data(*SOME_PRODUCTS)
    def test_get_data_on_products(self, kw):
        self._assert_get_data_not_empty(kw)

    @data(*GEOTAIL_FRAMES)
    def test_get_data_on_frames(self, kw):
        self._assert_get_data_not_empty(kw)

    @data(*GEOTAIL_SAMPLINGS)
    def test_get_data_on_samplings(self, kw):
        result = spz.cdpp3dview.get_data(**kw,
                                      disable_cache=True,
                                      disable_proxy=True)
        self.assertIsNotNone(result)
        self.assertGreater(len(result), 0)

        interval_secs = int(kw["sampling"])

        # make sure sampling is respected
        for i in range(len(result.time) - 1):
            t1 = result.time[i]
            t2 = result.time[i + 1]
            self.assertGreaterEqual(t2 - t1, interval_secs)

    def test_inventory_exists(self):
        self.assertIsInstance(
            spz.inventories.tree.cdpp3dview.Trajectories, SpeasyIndex)
        self.assertIsInstance(
            spz.inventories.tree.cdpp3dview.Trajectories.ASTEROID, SpeasyIndex)
        self.assertIsInstance(
            spz.inventories.tree.cdpp3dview.Trajectories.SPACECRAFT, SpeasyIndex)
        self.assertIsInstance(
            spz.inventories.tree.cdpp3dview.Trajectories.PLANET, SpeasyIndex)
        self.assertIsInstance(
            spz.inventories.tree.cdpp3dview.Trajectories.ASTEROID.Dimorphos, ParameterIndex)

    def test_get_data_accepts_coordinate_system_alias(self):
        # SSCWeb/UiowaEphTool call this kwarg 'coordinate_system'; 3dView's own REST API (and
        # thus this provider) calls it 'coordinate_frame'. Accept both spellings so switching
        # between trajectory providers doesn't require renaming a kwarg.
        result = spz.cdpp3dview.get_data(
            "GEOTAIL",
            datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
            datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc),
            coordinate_system="GSE",
            disable_cache=True,
            disable_proxy=True,
        )
        self.assertIsNotNone(result)
        self.assertGreater(len(result), 0)

    def test_get_frames(self):
        frames = spz.cdpp3dview.get_frames()
        self.assertGreater(len(frames), 0)
        self.assertIn('J2000', frames)
        self.assertIn('GSE', frames)

    def test_get_bodies(self):
        bodies = spz.cdpp3dview._get_bodies()
        self.assertGreater(len(bodies), 0)
        bodies_names = [b['name'] for b in bodies]
        self.assertIn('GEOTAIL', bodies_names)
        self.assertIn('MEX', bodies_names)

    def test_parameter_range(self):
        param_range = spz.cdpp3dview.parameter_range('GEOTAIL')
        self.assertIsNotNone(param_range)
        self.assertIsInstance(param_range[0], datetime)
        self.assertIsInstance(param_range[1], datetime)
        self.assertLess(param_range[0], param_range[1])


@unittest.skipIf(spz.config.core.disabled_providers.get().intersection({'cdpp3dview', '3DView'}), "cdpp3dview provider not available")
@ddt
class Cdpp3dViewTestErrorsCaught(unittest.TestCase):

    @data(
        {
            "product": "GEOTAIL",
            "start_time": datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc),
            "coordinate_frame": 'J2000',
            "sampling": "60",
        }
    )
    def test_get_data_wrong_kwarg(self, kw):
        with self.assertRaises(TypeError):
            spz.cdpp3dview.get_data(**kw,
                                 wrong_arg=True,
                                 )

    @data(
        {
            "product": "GEOTAIL",
            "start_time": datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc),
            "coordinate_frame": 'WRONG_FRAME',
            "sampling": "60",
        }
    )
    def test_get_data_wrong_frame(self, kw):
        with self.assertRaises(cdpp3dview.Cdpp3dViewWebException):
            spz.cdpp3dview.get_data(**kw,
                                 disable_cache=True,
                                 disable_proxy=True
                                 )

    def test_a_rejected_request_quotes_the_server(self):
        from unittest.mock import Mock, patch
        rejected = Mock(status_code=400, ok=False, text="No data found: Command execution error found")
        real_get = cdpp3dview.http.get

        def only_intercept_the_trajectory(url, *args, **kwargs):
            return rejected if "get_trajectory" in url else real_get(url, *args, **kwargs)

        with patch.object(cdpp3dview.http, "get", side_effect=only_intercept_the_trajectory):
            with self.assertRaisesRegex(cdpp3dview.Cdpp3dViewWebException, "No data found: Command execution"):
                spz.cdpp3dview.get_data("GEOTAIL", datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
                                        datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc),
                                        disable_cache=True, disable_proxy=True)

    def test_get_data_conflicting_coordinate_aliases_raises(self):
        # coordinate_system is just an alias for coordinate_frame -- passing both with different
        # values is ambiguous and must fail loudly, not silently prefer one. Raised before any
        # network call, so no cache/proxy kwargs are needed here.
        start = datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc)
        stop = datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc)
        with self.assertRaises(cdpp3dview.Cdpp3dViewWebException):
            spz.cdpp3dview.get_data("GEOTAIL", start, stop,
                                    coordinate_frame="GSE", coordinate_system="J2000")

    @data(
        {
            "product": "GEOTAIL",
            "start_time": datetime(1800, 1, 1, 0, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(1800, 1, 2, 0, 0, 0, tzinfo=timezone.utc),
            "coordinate_frame": 'J2000',
            "sampling": "60",
        }
    )
    def test_get_data_off_range(self, kw):

        with self.assertLogs(level="WARNING") as cm:
            traj = spz.cdpp3dview.get_data(**kw,
                                        disable_cache=True,
                                        disable_proxy=True
                                        )
        self.assertIsNone(traj)
        self.assertIn(
            f"You are requesting {kw.get('product')} outside of its definition range", cm.output[0])


TRANSFORM_START = datetime(2015, 10, 16, 0, 0, 0, tzinfo=timezone.utc)
TRANSFORM_STOP = datetime(2015, 10, 16, 2, 0, 0, tzinfo=timezone.utc)


def _get_transform(source="GSE", target="GSM", **kwargs):
    return spz.cdpp3dview.get_data(f"Transforms/{source}", TRANSFORM_START, TRANSFORM_STOP,
                                   coordinate_frame=target, sampling="600", **kwargs)


@unittest.skipIf(spz.config.core.disabled_providers.get().intersection({'cdpp3dview', '3DView'}),
                 "cdpp3dview provider not available")
@ddt
class Cdpp3dViewTransforms(unittest.TestCase):

    @data(datetime(2015, 10, 16, tzinfo=timezone.utc), datetime(2016, 1, 16, tzinfo=timezone.utc))
    def test_times_match_the_requested_range(self, start):
        # 3DView before V2.26 put the CDF times a month early, except in January
        m = spz.cdpp3dview.get_data("Transforms/GSE", start, start.replace(hour=2), coordinate_frame="GSM",
                                    sampling="600", disable_cache=True, disable_proxy=True)
        first = np.datetime64(start.replace(tzinfo=None), "ns")
        expected = first + np.arange(12) * np.timedelta64(10, "m")
        np.testing.assert_array_equal(m.time, expected)

    @data("MMS1", "Transforms/GSE")
    def test_stop_time_is_excluded_without_the_cache(self, product):
        # 3DView includes the stop time; speasy ranges are [start, stop), as the cache already returns them
        var = spz.cdpp3dview.get_data(product, TRANSFORM_START, TRANSFORM_STOP, coordinate_frame="GSM",
                                      sampling="600", disable_cache=True, disable_proxy=True)
        self.assertLess(var.time[-1], np.datetime64(TRANSFORM_STOP.replace(tzinfo=None), "ns"))

    def test_keeps_the_server_description(self):
        m = _get_transform(disable_cache=True, disable_proxy=True)
        self.assertEqual(m.meta["CATDESC"], "Matrices from GSE to GSM frame")

    def test_returns_one_rotation_matrix_per_time_step(self):
        m = _get_transform(disable_cache=True, disable_proxy=True)
        self.assertEqual(m.values.shape[1:], (3, 3))
        self.assertGreater(len(m), 1)
        identities = m.values @ m.values.transpose(0, 2, 1)
        np.testing.assert_allclose(identities, np.broadcast_to(np.eye(3), identities.shape), atol=1e-5)

    def test_is_tagged_with_source_and_target_frames(self):
        m = _get_transform(disable_cache=True, disable_proxy=True)
        self.assertEqual(m.meta["COORDINATE_SYSTEM"], "GSE")
        self.assertEqual(m.meta["TARGET_SYSTEM"], "GSM")
        self.assertEqual(m.meta["TENSOR_ORDER"], 2)

    def test_matrices_map_source_vectors_to_target_frame(self):
        # v_target = M @ v_source (CAA and SPICE convention); M.T @ v_source lands thousands of km off
        pos = {frame: spz.cdpp3dview.get_data("MMS1", TRANSFORM_START, TRANSFORM_STOP, coordinate_frame=frame,
                                              sampling="600", disable_cache=True, disable_proxy=True)
               for frame in ("GSE", "GSM")}
        m = _get_transform(disable_cache=True, disable_proxy=True)
        np.testing.assert_array_equal(m.time, pos["GSE"].time)
        rotated = np.einsum("nij,nj->ni", m.values, pos["GSE"].values)
        np.testing.assert_allclose(rotated, pos["GSM"].values, atol=10.)

    def test_works_through_top_level_get_data(self):
        m = spz.get_data("cdpp3dview/Transforms/GSE", TRANSFORM_START, TRANSFORM_STOP, coordinate_frame="GSM",
                         disable_cache=True, disable_proxy=True)
        self.assertEqual(m.meta["TARGET_SYSTEM"], "GSM")

    def test_cache_keeps_target_frames_apart(self):
        to_gsm = _get_transform(target="GSM")
        to_sm = _get_transform(target="SM")
        self.assertEqual(to_sm.meta["TARGET_SYSTEM"], "SM")
        self.assertFalse(np.allclose(to_gsm.values, to_sm.values))

    def test_unknown_target_frame_raises(self):
        with self.assertRaisesRegex(cdpp3dview.Cdpp3dViewWebException, "(?s)NOPE.*Available frames"):
            _get_transform(target="NOPE", disable_cache=True, disable_proxy=True)

    def test_unknown_source_frame_raises(self):
        with self.assertRaisesRegex(cdpp3dview.Cdpp3dViewWebException, "(?s)NOPE.*Available frames"):
            _get_transform(source="NOPE", disable_cache=True, disable_proxy=True)

    def test_trajectories_are_tagged_with_their_frame(self):
        traj = spz.cdpp3dview.get_data("MMS1", TRANSFORM_START, TRANSFORM_STOP, coordinate_frame="GSM",
                                       sampling="600")
        self.assertEqual(traj.meta["COORDINATE_SYSTEM"], "GSM")

    def test_accepts_a_parameter_index(self):
        index = ParameterIndex(name="GSE", provider="cdpp3dview", uid="Transforms/GSE")
        m = spz.cdpp3dview.get_data(index, TRANSFORM_START, TRANSFORM_STOP, coordinate_frame="GSM",
                                    disable_cache=True, disable_proxy=True)
        self.assertEqual(m.meta["TARGET_SYSTEM"], "GSM")

    def test_trajectories_accept_a_parameter_index(self):
        index = spz.cdpp3dview._to_parameter_index("MMS1")
        traj = spz.cdpp3dview.get_data(index, TRANSFORM_START, TRANSFORM_STOP, coordinate_frame="GSE",
                                       disable_cache=True, disable_proxy=True)
        self.assertEqual(traj.meta["COORDINATE_SYSTEM"], "GSE")

    def test_range_does_not_need_the_inventory(self):
        # an inventory served by an older proxy has no Transforms nodes
        self.assertIsNotNone(spz.cdpp3dview.parameter_range("Transforms/NOT_IN_ANY_INVENTORY"))

    def test_far_future_is_in_range(self):
        m = spz.cdpp3dview.get_data("Transforms/GSE", "2101-01-01", "2101-01-01T02", coordinate_frame="GSM",
                                    disable_cache=True, disable_proxy=True)
        self.assertIsNotNone(m)

    def test_inventory_lists_one_transform_per_source_frame(self):
        root = spz.cdpp3dview.build_inventory(SpeasyIndex(name="root", provider="cdpp3dview", uid=""))
        gse = root.Transforms.GSE
        self.assertIsInstance(gse, ParameterIndex)
        self.assertEqual(gse.spz_uid(), "Transforms/GSE")
        transforms = [node for node in root.Transforms.__dict__.values() if isinstance(node, ParameterIndex)]
        self.assertEqual(len(transforms), len(spz.cdpp3dview.get_frames()))


if __name__ == '__main__':
    unittest.main()


@unittest.skipIf(spz.config.core.disabled_providers.get().intersection({'cdpp3dview', '3DView'}),
                 "cdpp3dview provider not available")
class ConditionalRequest(unittest.TestCase):
    def test_if_modified_since_header_is_a_valid_http_date(self):
        """The same RFC 7231 bug was fixed in three places; only cda had a test.

        ``datetime.ctime()`` produces "Thu Jan  1 00:00:00 2026", which is not a
        valid HTTP-date, and makes this server answer 400.
        """
        from unittest.mock import Mock, patch

        not_modified = Mock(status_code=304, ok=True)
        real_get = cdpp3dview.http.get

        def only_intercept_the_trajectory(url, *args, **kwargs):
            # the decorators around _get_trajectory do their own requests (the
            # parameter range lookup); intercepting those too made this test pass
            # or fail depending on whether that range happened to be cached
            if "get_trajectory" in url:
                return not_modified
            return real_get(url, *args, **kwargs)

        with patch.object(cdpp3dview.http, "get",
                          side_effect=only_intercept_the_trajectory) as http_get:
            result = spz.cdpp3dview._get_trajectory(
                product="GEOTAIL",
                start_time=datetime(1992, 7, 30, 1, 0, 0, tzinfo=timezone.utc),
                stop_time=datetime(1992, 7, 30, 2, 0, 0, tzinfo=timezone.utc),
                coordinate_frame="GSE",
                if_newer_than=datetime(2026, 1, 1, tzinfo=timezone.utc),
                disable_cache=True,
                disable_proxy=True,
            )

        self.assertIsNone(result)  # 304 means "not modified", keep what we have
        trajectory_calls = [c for c in http_get.call_args_list if "get_trajectory" in c.args[0]]
        self.assertEqual(1, len(trajectory_calls))
        self.assertEqual(trajectory_calls[0].kwargs["headers"]["If-Modified-Since"],
                         "Thu, 01 Jan 2026 00:00:00 GMT")


@unittest.skipIf(spz.config.core.disabled_providers.get().intersection({'cdpp3dview', '3DView'}), "cdpp3dview provider not available")
class Cdpp3dViewFramesWithProxyInventory(unittest.TestCase):
    # When the inventory is served by the speasy proxy, build_inventory() never
    # runs locally and self._frames stays empty for the whole session. get_frames
    # must then fetch the list itself instead of silently returning [].

    def setUp(self):
        self._saved_frames = spz.cdpp3dview._frames
        spz.cdpp3dview._frames = []

    def tearDown(self):
        spz.cdpp3dview._frames = self._saved_frames

    def test_get_frames_builds_lazily_when_inventory_came_from_proxy(self):
        from unittest.mock import patch
        with patch.object(spz.cdpp3dview, '_build_frames_list', return_value=['J2000', 'GSE']) as build:
            self.assertEqual(spz.cdpp3dview.get_frames(), ['J2000', 'GSE'])
            self.assertEqual(spz.cdpp3dview.get_frames(), ['J2000', 'GSE'])
        self.assertEqual(build.call_count, 1)

    def test_get_frames_stays_empty_when_service_unreachable(self):
        from unittest.mock import patch
        with patch.object(spz.cdpp3dview, '_build_frames_list', side_effect=IOError("service down")):
            self.assertEqual(spz.cdpp3dview.get_frames(), [])


class Cdpp3dViewFramesUnreachable(unittest.TestCase):
    # 3DView down while the proxy or the local cache can still serve data: the requested frame used to be
    # silently replaced by J2000, so a GSE request got J2000 positions back with only a warning
    def _requested_frame(self, **kwargs):
        from unittest.mock import patch
        provider = object.__new__(cdpp3dview.Cdpp3dViewWebservice)   # not started, 3DView is never contacted
        with patch.object(provider, 'get_frames', return_value=[]), \
                patch.object(provider, '_get_trajectory', return_value=None) as trajectory:
            provider.get_data('Pioneer10', datetime(2020, 1, 1, tzinfo=timezone.utc),
                              datetime(2020, 1, 2, tzinfo=timezone.utc), **kwargs)
        return trajectory.call_args.kwargs['coordinate_frame']

    def test_the_requested_frame_is_kept(self):
        self.assertEqual(self._requested_frame(coordinate_frame='GSE'), 'GSE')

    def test_the_default_frame_is_still_j2000(self):
        self.assertEqual(self._requested_frame(), 'J2000')


class _FlakyJsonServer:
    """Answers each GET with the next (status, body) in `replies`, repeating the last one."""

    def __init__(self, replies):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        pending = list(replies)

        class _Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                status, body = pending.pop(0) if len(pending) > 1 else pending[0]
                self.send_response(status)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *args):
                pass

        self._server = ThreadingHTTPServer(('127.0.0.1', 0), _Handler)
        threading.Thread(target=self._server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self._server.server_address[1]}"

    def close(self):
        self._server.shutdown()
        self._server.server_close()


class Cdpp3dViewInventoryRequests(unittest.TestCase):
    # 3DView's gateway sometimes answers a lone 502 with an empty body; it used to reach
    # response.json() unretried and fail with a JSONDecodeError (flaky test_get_bodies in CI).

    def test_retries_a_transient_bad_gateway(self):
        server = _FlakyJsonServer([(502, b""), (200, b'{"bodies": []}')])
        self.addCleanup(server.close)
        self.assertEqual(cdpp3dview._get_json(f"{server.url}/get_bodies"), {"bodies": []})

    def test_reports_http_errors_instead_of_decoding_them(self):
        server = _FlakyJsonServer([(404, b"not found")])
        self.addCleanup(server.close)
        with self.assertRaises(cdpp3dview.Cdpp3dViewWebException):
            cdpp3dview._get_json(f"{server.url}/get_bodies")
