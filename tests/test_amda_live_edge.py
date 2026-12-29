"""AMDA can append data while its observation tree is cached (#470)."""

import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from speasy.core.impex import ImpexProvider
from speasy.core.inventory import ProviderInventory
from speasy.core.inventory.indexes import DatasetIndex, ParameterIndex
from speasy.data_providers.amda import AmdaWebservice
from speasy.inventories import flat_inventories


class RecentAMDAData(unittest.TestCase):
    def setUp(self):
        self.now = datetime.now(timezone.utc)
        self.start = self.now - timedelta(hours=6)
        self.end = self.now - timedelta(hours=20)
        self.dataset = DatasetIndex("wind", "amda", "wind", meta={"stop_date": self.end})
        self.parameter = ParameterIndex("sw_v_real", "amda", "sw_v_real", meta={
            "dataset": "wind", "start_date": self.now - timedelta(days=10), "stop_date": self.end,
        })
        # Use a local inventory and replace only the download beneath AMDA's decorators.
        self.provider = AmdaWebservice.__new__(AmdaWebservice)
        self.provider.provider_name = "amda"
        inventory = ProviderInventory()
        self.provider.flat_inventory = inventory
        inventory.datasets["wind"] = self.dataset
        inventory.parameters["sw_v_real"] = self.parameter

    def fetch(self, start, stop):
        """Call the normal AMDA path without reading cached data or a remote service."""
        with mock.patch.dict(flat_inventories.__dict__, amda=self.provider.flat_inventory):
            return self.provider.get_data("sw_v_real", start, stop, output_format="CDF_ISTP",
                                          disable_cache=True, disable_proxy=True)

    @mock.patch.object(ImpexProvider, "_get_parameter")
    def test_recent_data_can_arrive_after_the_inventory_stop(self, download):
        self.assertIs(self.fetch(self.start, self.now), download.return_value)
        download.assert_called_once()
        self.assertEqual(self.provider.parameter_range("sw_v_real").stop_time, self.end)

    @mock.patch.object(ImpexProvider, "_get_parameter")
    def test_no_download_before_coverage_in_the_future_or_after_an_old_stop(self, download):
        self.assertIsNone(self.fetch(self.now - timedelta(days=12), self.now - timedelta(days=11)))
        self.assertIsNone(self.fetch(self.now + timedelta(hours=1), self.now + timedelta(hours=2)))
        self.parameter.stop_date = self.now - timedelta(days=2)
        self.assertIsNone(self.fetch(self.start, self.now))
        download.assert_not_called()

    @mock.patch.object(ImpexProvider, "_get_parameter")
    def test_restricted_datasets_keep_their_inventory_limits(self, download):
        self.dataset.timeRestriction = self.now - timedelta(days=2)
        self.assertIsNone(self.fetch(self.start, self.now))
        download.assert_not_called()

    @mock.patch.object(ImpexProvider, "_get_parameter")
    def test_private_parameters_keep_their_inventory_limits(self, download):
        self.parameter.is_public = False
        self.assertIsNone(self.fetch(self.start, self.now))
        download.assert_not_called()
