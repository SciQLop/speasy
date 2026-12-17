#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Tests for `speasy` package."""
import os
import unittest
from unittest import mock
from datetime import datetime, timezone

from ddt import data, ddt, unpack

import speasy as spz
from csa_status import skip_if_csa_down
from speasy.core.requests_scheduling.request_dispatch import _enabled_provider_names


# virtual serves locally registered products: it has no server to rebuild its inventory from
_LOCAL_INVENTORY_PROVIDERS = {'virtual'}


def _refreshable_providers():
    return [name for name in _enabled_provider_names() if name not in _LOCAL_INVENTORY_PROVIDERS]


def _started_providers():
    return [name for name in _refreshable_providers() if getattr(spz, name) is not None]


def _has_products(provider):
    """Without the proxy, hapi only lists its servers up front, their products load on first access."""
    if len(spz.inventories.flat_inventories.__dict__[provider].parameters) >= 1:
        return True
    from speasy.core.hapi.inventory import HapiServerIndex
    return any(isinstance(node, HapiServerIndex) for node in spz.inventories.tree.__dict__[provider].__dict__.values())


@ddt
class SpeasyGetData(unittest.TestCase):
    def setUp(self):
        environment = mock.patch.dict(os.environ, {spz.config.proxy.enabled.env_var_name: "True",
                                                   spz.config.proxy.url.env_var_name:
                                                       "http://sciqlop.lpp.polytechnique.fr/cache"})
        environment.start()
        self.addCleanup(environment.stop)

    @data(
        {
            "product": "cdaweb/MMS2_SCM_SRVY_L2_SCSRVY/mms2_scm_acb_gse_scsrvy_srvy_l2",
            "start_time": datetime(2016, 6, 1, tzinfo=timezone.utc),
            "stop_time": datetime(2016, 6, 1, 0, 10, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": "cda/THA_L2_FGM/tha_fgl_gsm",
            "start_time": datetime(2014, 6, 1, tzinfo=timezone.utc),
            "stop_time": datetime(2014, 6, 1, 0, 10, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": "cdaweb/THA_L2_FGM/tha_fgl_gsm",
            "start_time": datetime(2015, 6, 1, 23, 50, tzinfo=timezone.utc),
            "stop_time": datetime(2015, 6, 2, 0, 10, tzinfo=timezone.utc),
            "disable_proxy": False
        },
        {
            "product": "amda/c1_hia_prest",
            "start_time": datetime(2016, 1, 8, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(2016, 1, 8, 1, 0, 10, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": "amda/c1_b_gsm",
            "start_time": datetime(2006, 1, 8, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(2006, 1, 8, 1, 0, 10, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": "amda/c1_b_gsm",
            "start_time": datetime(2016, 1, 8, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(2016, 1, 8, 1, 0, 10, tzinfo=timezone.utc),
            "disable_proxy": False
        },
        {
            "product": "sscweb/moon",
            "start_time": datetime(2006, 1, 8, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(2006, 1, 8, 10, 0, 0, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": "csa/C1_CP_EFW_L3_P/Spacecraft_potential__C1_CP_EFW_L3_P",
            "start_time": datetime(2006, 1, 8, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(2006, 1, 8, 2, 0, 0, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": spz.inventories.data_tree.amda.Parameters.THEMIS.THEMIS_A.FGM.tha_fgm_s.tha_bs_gsm,
            "start_time": datetime(2008, 1, 8, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(2008, 1, 8, 3, 0, 0, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": spz.inventories.data_tree.amda.Catalogs.SharedCatalogs.MARS.MEXShockCrossings
        },
        {
            "product": spz.inventories.data_tree.amda.TimeTables.SharedTimeTables.EARTH.Event_list_tail_hall_reconnection_SC1
        },
        {
            "product": spz.inventories.data_tree.ssc.Trajectories.ace,
            "start_time": '2018-06-01',
            "stop_time": '2018-06-02'
        },
        {
            "product": 'amda/jedi_i90_flux',
            "start_time": '2023-01-04T07:51',
            "stop_time": '2023-01-04T07:52',
            "disable_proxy": True,
            "product_inputs": {
                'lookdir': "1"
            }
        }
    )
    def test_get_data(self, kw):
        if "GITHUB_ACTION" in os.environ and os.environ.get("RUNNER_OS") == "Windows":
            self.skipTest("skip weirdly failing tests on windows")
        if str(kw.get("product", "")).startswith("csa/"):
            skip_if_csa_down(self)
        result = spz.get_data(**kw,
                              disable_cache=True)
        self.assertIsNotNone(result)
        self.assertGreater(len(result), 0)

    @data(
        {
            "product": "cdaweb/MMS2_SCM_SRVY_L2_SCSRVY/mms2_scm_acb_gse_scsrvy_srvy_l2",
            "start_time": datetime(2016, 6, 1, tzinfo=timezone.utc),
            "stop_time": datetime(2016, 6, 1, 0, 10, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": "cda/THA_L2_FGM/tha_fgl_gsm",
            "start_time": datetime(2014, 6, 1, tzinfo=timezone.utc),
            "stop_time": datetime(2014, 6, 1, 0, 10, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": "sscweb/moon",
            "start_time": datetime(2006, 1, 8, 1, 0, 0, tzinfo=timezone.utc),
            "stop_time": datetime(2006, 1, 8, 10, 0, 0, tzinfo=timezone.utc),
            "disable_proxy": True
        },
        {
            "product": 'uiowaephtool/Callisto_Cassini_Co-rotational',
            "start_time": "2006-01-08T00:00:00",
            "stop_time": "2006-01-09T00:00:00",
            "disable_proxy": True
        },
        {
            "product": spz.inventories.data_tree.amda.Catalogs.SharedCatalogs.MARS.MEXShockCrossings
        }
    )
    def test_get_data_prefer_cache(self, kw):
        """This ensures that prefer_cache is accepted but not necessarily works as expected"""
        spz.get_data(**kw)
        result = spz.get_data(**kw, prefer_cache=True)
        self.assertIsNotNone(result)
        self.assertGreater(len(result), 0)

    def test_get_several_product_on_several_ranges(self):
        result = spz.get_data(
            [spz.inventories.data_tree.ssc.Trajectories.ace,
             "cda/THA_L2_FGM/tha_fgl_gsm"],
            [['2018-06-01', '2018-06-01T01'], ['2018-06-03', '2018-06-03T01']]
        )
        self.assertIsNotNone(result)
        self.assertEqual(len(result), 2)
        self.assertEqual(len(result[0]), 2)
        self.assertEqual(len(result[1]), 2)

    def test_get_data_wrong_path(self):
        with self.assertRaises(ValueError):
            spz.get_data('wrong/path', datetime.now(), datetime.now())


@ddt
class SpeasyModule(unittest.TestCase):
    def test_can_list_providers(self):
        l = spz.list_providers()
        if spz.config.core.disabled_providers.get().intersection({'cdpp3dview', '3DView'}):
            expected_providers = sorted(['amda', 'cdaweb', 'cda', 'sscweb', 'ssc', 'csa', 'archive', 'generic_archive', 'file', 'uiowaephtool', 'UiowaEphTool', 'hapi', 'virtual'])
        else:
            expected_providers = sorted(['amda', 'cdaweb', 'cda', 'cdpp3dview', '3DView', 'sscweb', 'ssc', 'csa', 'archive', 'generic_archive', 'file', 'uiowaephtool', 'UiowaEphTool', 'hapi', 'virtual'])
        self.assertListEqual(sorted(l), expected_providers)

    @data(*[(provider,) for provider in _refreshable_providers()])
    @unpack
    def test_can_update_inventories(self, provider):
        if getattr(spz, provider) is None:
            self.skipTest(f"{provider} failed to start")
        getattr(spz, provider).flat_inventory.clear()
        spz.inventories.tree.__dict__[provider].clear()
        self.assertEqual(
            len(spz.inventories.flat_inventories.__dict__[provider].parameters), 0)
        getattr(spz, provider).update_inventory()
        self.assertTrue(_has_products(provider))

    def test_can_update_inventories_all_at_once_from_proxy(self):
        providers = _started_providers()
        for provider in providers:
            getattr(spz, provider).flat_inventory.clear()
            spz.inventories.tree.__dict__[provider].clear()

        for provider in providers:
            self.assertEqual(
                len(spz.inventories.flat_inventories.__dict__[provider].parameters), 0)

        spz.update_inventories()

        for provider in providers:
            self.assertTrue(_has_products(provider), provider)

    def test_can_update_inventories_all_at_once_without_proxy(self):
        if "SPEASY_INVENTORY_TESTS" not in os.environ:
            self.skipTest("Inventory tests disabled")
        providers = _started_providers()
        for provider in providers:
            spz.inventories.flat_inventories.__dict__[
                provider].parameters.clear()

        with mock.patch.dict(os.environ, {spz.config.proxy.enabled.env_var_name: "False"}):
            for provider in providers:
                getattr(spz, provider).flat_inventory.clear()
                spz.inventories.tree.__dict__[provider].clear()

            for provider in providers:
                self.assertEqual(
                    len(spz.inventories.flat_inventories.__dict__[provider].parameters), 0)

            spz.update_inventories()

        for provider in providers:
            self.assertTrue(_has_products(provider), provider)

    def test_raises_if_product_path_is_broken(self):
        with self.assertRaises(ValueError):
            spz.get_data('this_misses_a_slash', datetime.now(), datetime.now())

    def test_raises_if_product_is_worng_type(self):
        with self.assertRaises(TypeError):
            spz.get_data(None, datetime.now(), datetime.now())

    def test_warns_if_proxy_is_disabled(self):
        import importlib
        with mock.patch.dict(os.environ, {spz.config.proxy.enabled.env_var_name: "False"}), self.assertWarns(UserWarning):
            importlib.reload(spz.core.proxy)
        importlib.reload(spz.core.proxy)


if __name__ == '__main__':
    unittest.main()
