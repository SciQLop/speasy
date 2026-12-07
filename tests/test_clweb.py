"""Tests for the CLWeb provider."""
import os
import unittest

_HERE_ = os.path.dirname(os.path.abspath(__file__))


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


class ClwebInventoryParsing(unittest.TestCase):
    def test_parser_keeps_every_parameter_of_the_xml(self):
        from speasy.core.impex.parser import ImpexXMLParser
        from speasy.core.inventory import ProviderInventory
        from speasy.data_providers.clweb.ws import clweb_name_mapping
        with open(os.path.join(_HERE_, 'resources', 'clweb_tree.xml')) as xml_file:
            xml = xml_file.read()
        root = ImpexXMLParser.parse(xml, 'clweb', clweb_name_mapping)
        inventory = ProviderInventory()
        inventory.update(root)
        self.assertEqual(len(inventory.parameters), xml.count('<parameter '))


class ClwebGetParameter(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_get_data_returns_the_orbit_as_a_variable(self):
        from speasy.products import SpeasyVariable
        var = self.clweb.get_data("IT_EPHEMERIS_ORBIT_FM3I(1,2,3)", "1995-08-18", "1995-08-19")
        self.assertIsInstance(var, SpeasyVariable)
        self.assertEqual(var.values.shape, (144, 3))


class ClwebGetTimetable(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_get_data_returns_the_shared_timetable(self):
        from speasy.products import TimeTable
        timetable = self.clweb.get_data("test1.xml")
        self.assertIsInstance(timetable, TimeTable)
        self.assertEqual(len(timetable), 2)
