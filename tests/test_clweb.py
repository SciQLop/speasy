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

    def test_user_cache_retention_defaults_to_15_minutes(self):
        from speasy.config import clweb as clweb_cfg
        self.assertEqual(clweb_cfg.user_cache_retention.default, "900")
        self.assertIsInstance(clweb_cfg.user_cache_retention(), int)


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


class ClwebTimetableParsing(unittest.TestCase):
    def test_timetable_file_gives_its_two_intervals(self):
        from datetime import datetime, timezone
        from speasy.data_providers.clweb.ws import clweb_load_timetable
        timetable = clweb_load_timetable(os.path.join(_HERE_, 'resources', 'clweb_timetable_test1.xml'))
        self.assertEqual(len(timetable), 2)
        self.assertEqual(timetable[0].start_time, datetime(2001, 2, 4, 19, 35, 37, tzinfo=timezone.utc))
        self.assertEqual(timetable[1].stop_time, datetime(2001, 2, 4, 21, 57, 0, tzinfo=timezone.utc))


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


class ClwebServerCheck(unittest.TestCase):
    def test_dispatcher_sees_clweb_down_when_its_server_does_not_answer(self):
        from unittest.mock import patch
        from speasy.config import clweb as clweb_cfg
        from speasy.core.requests_scheduling import request_dispatch as rd
        from speasy.data_providers.clweb import ClwebWebservice
        with patch("speasy.data_providers.clweb.ws.is_server_up", return_value=False) as check:
            self.assertFalse(rd._is_server_up(ClwebWebservice))
        check.assert_called_once_with(url=clweb_cfg.entry_point())


class ClwebGetComponent(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_get_data_on_a_component_keeps_its_column_only(self):
        var = self.clweb.get_data("IT_EPHEMERIS_ORBIT_FM3I(1)", "1995-08-18", "1995-08-19")
        self.assertEqual(var.columns, ["X_gsm_Rt"])
        self.assertEqual(var.values.shape, (144, 1))


class ClwebGetDataset(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_get_data_on_a_dataset_gives_each_of_its_parameters(self):
        from speasy.products import Dataset
        dataset = self.clweb.get_data("INTERBALL-TAIL:EPHEMERIS:ORBIT_FM3I", "1995-08-18", "1995-08-19")
        self.assertIsInstance(dataset, Dataset)
        self.assertEqual(dataset["position in GSM"].values.shape, (144, 3))


class ClwebParameterCache(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_same_get_data_twice_downloads_only_once(self):
        from unittest.mock import patch
        client = self.clweb.client
        with patch.object(client, 'get_parameter', wraps=client.get_parameter) as download:
            self.clweb.get_data("IT_EPHEMERIS_ORBIT_FM3I(1,2,3)", "1995-08-18", "1995-08-19")
            downloads_after_first_call = download.call_count
            self.clweb.get_data("IT_EPHEMERIS_ORBIT_FM3I(1,2,3)", "1995-08-18", "1995-08-19")
        self.assertEqual(download.call_count, downloads_after_first_call)


class ClwebInventoryCache(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_obs_data_tree_is_downloaded_only_once(self):
        from unittest.mock import patch
        client = self.clweb.client
        with patch.object(client, 'get_obs_data_tree', wraps=client.get_obs_data_tree) as download:
            self.clweb._get_obs_data_tree()
            downloads_after_first_call = download.call_count
            self.clweb._get_obs_data_tree()
        self.assertEqual(download.call_count, downloads_after_first_call)

    def test_timetables_tree_is_downloaded_only_once(self):
        from unittest.mock import patch
        client = self.clweb.client
        with patch.object(client, 'get_time_table_list', wraps=client.get_time_table_list) as download:
            self.clweb._get_timetables_tree()
            downloads_after_first_call = download.call_count
            self.clweb._get_timetables_tree()
        self.assertEqual(download.call_count, downloads_after_first_call)


class ClwebTimetableCache(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_same_timetable_twice_downloads_only_once(self):
        from unittest.mock import patch
        client = self.clweb.client
        with patch.object(client, 'get_timetable', wraps=client.get_timetable) as download:
            self.clweb.get_timetable("test1.xml")
            downloads_after_first_call = download.call_count
            self.clweb.get_timetable("test1.xml")
        self.assertEqual(download.call_count, downloads_after_first_call)


class ClwebParameterRange(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_get_data_outside_the_parameter_range_does_not_ask_clweb(self):
        from unittest.mock import patch
        client = self.clweb.client
        with patch.object(client, 'get_parameter', wraps=client.get_parameter) as download:
            var = self.clweb.get_data("IT_EPHEMERIS_ORBIT_FM3I(1,2,3)", "1990-01-01", "1990-01-02",
                                      disable_cache=True)
        self.assertIsNone(var)
        self.assertEqual(download.call_count, 0)


class ClwebAllowedKwargs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from speasy.data_providers.clweb import ClwebWebservice
        cls.clweb = ClwebWebservice()

    def test_misspelled_keyword_argument_is_refused(self):
        with self.assertRaises(TypeError):
            self.clweb.get_data("IT_EPHEMERIS_ORBIT_FM3I(1,2,3)", "1995-08-18", "1995-08-19", disable_cach=True)
