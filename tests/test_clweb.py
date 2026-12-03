"""Tests for the CLWeb provider."""
import unittest


class ClwebImport(unittest.TestCase):
    def test_provider_class_can_be_imported(self):
        from speasy.data_providers.clweb import ClwebWebservice  # noqa: F401

    def test_provider_is_named_clweb(self):
        from speasy.data_providers.clweb import ClwebWebservice
        self.assertEqual(ClwebWebservice.NAME, 'clweb')


class ClwebConfig(unittest.TestCase):
    def test_entry_point_defaults_to_clweb_server(self):
        from speasy.config import clweb as clweb_cfg
        self.assertEqual(clweb_cfg.entry_point.default, "https://clweb.irap.omp.eu")


class ClwebCapabilities(unittest.TestCase):
    def test_capabilities_are_the_four_documented_endpoints(self):
        from speasy.core.impex import ImpexEndpoint
        from speasy.data_providers.clweb.ws import clweb_capabilities
        self.assertCountEqual(clweb_capabilities, [ImpexEndpoint.OBSTREE, ImpexEndpoint.GETPARAM,
                                                   ImpexEndpoint.LISTTT, ImpexEndpoint.GETTT])


class ClwebInventory(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_inventory_has_parameters(self):
        self.assertGreater(len(self.clweb.flat_inventory.parameters), 0)

    def test_inventory_has_timetables(self):
        self.assertGreater(len(self.clweb.flat_inventory.timetables), 0)
