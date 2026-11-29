#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Tests for `amda` package."""
import os
import unittest
import uuid
from unittest import mock
from datetime import datetime, timezone

import numpy as np
import speasy as spz
from ddt import data, ddt, unpack
from speasy.config import amda as amda_cfg
from speasy.inventories import flat_inventories
from speasy.products import SpeasyVariable
from speasy.core.impex import ImpexProductType
from speasy.core.impex.exceptions import MissingCredentials, BadTemplateArgDefinition
from speasy.core.impex.parser import ImpexXMLParser, to_xmlid

_HERE_ = os.path.dirname(os.path.abspath(__file__))


def has_amda_creds() -> bool:
    return spz.config.amda.username() != "" and spz.config.amda.password() != ""


class UserProductsRequestsWithoutCreds(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if has_amda_creds():
            spz.amda.reset_credentials()

    @classmethod
    def tearDownClass(cls):
        if has_amda_creds():
            spz.amda.reset_credentials(spz.config.amda.username(), spz.config.amda.password())

    def test_get_user_timetables(self):
        with self.assertRaises(MissingCredentials):
            spz.amda.get_user_timetable("Id doesn't matter")

    def test_get_user_parameters(self):
        with self.assertRaises(MissingCredentials):
            spz.amda.get_user_parameter("Id doesn't matter", start_time="2016-06-01", stop_time="2016-06-01T12:00:00")

    def test_get_user_catalogs(self):
        with self.assertRaises(MissingCredentials):
            spz.amda.get_user_catalog("Id doesn't matter")


class RejectedCredentials(unittest.TestCase):
    def tearDown(self):
        spz.amda.reset_credentials(spz.config.amda.username(), spz.config.amda.password())

    def test_public_data_still_works_and_user_is_told_how_to_fix_credentials(self):
        with self.assertWarnsRegex(UserWarning, r"amda rejected.*SPEASY_AMDA_USERNAME"):
            spz.amda.reset_credentials("bad", "bad")
        self.assertIsNotNone(spz.get_data("amda/imf", "2020-01-01", "2020-01-01T00:30:00"))


@ddt
class PrivateListsAreCachedPerUser(unittest.TestCase):
    def setUp(self):
        self.client = spz.amda.client
        self.saved = (self.client.username, self.client.password)

    def tearDown(self):
        self.client.reset_credentials(*self.saved)

    @data("_get_user_timetables_tree", "_get_user_catalogs_tree", "_get_derived_parameter_tree",
          "_get_private_parameter_tree")
    def test_another_user_does_not_get_the_previous_user_list(self, getter):
        from speasy.core.impex import ImpexProvider
        users = [f"user-{uuid.uuid4()}" for _ in range(2)]
        with mock.patch.object(ImpexProvider, getter, lambda provider: f"list of {provider.client.username}"):
            for user in users:
                self.client.reset_credentials(user, "pw")
                self.assertEqual(getattr(spz.amda, getter)(), f"list of {user}")


_USER_TREES = {
    "_get_user_timetables_tree": ("<timetabList/>", "MyTimeTables"),
    "_get_user_catalogs_tree": ("<catalogList/>", "MyCatalogs"),
    "_get_derived_parameter_tree": ("<ws><paramList/></ws>", "DerivedParameters"),
    "_get_private_parameter_tree": ("<dataRoot><dataCenter name='AMDA'/></dataRoot>", "PrivateParameters"),
}


def _user_tree_nodes(root) -> dict:
    return {"MyTimeTables": root.TimeTables.__dict__.get("MyTimeTables"),
            "MyCatalogs": root.Catalogs.__dict__.get("MyCatalogs"),
            "DerivedParameters": root.__dict__.get("DerivedParameters"),
            "PrivateParameters": root.__dict__.get("PrivateParameters")}


@ddt
class FailedUserTreeRequest(unittest.TestCase):
    """A user's list that can't be downloaded (the request returns None) must cost only its own node, not the
    whole private inventory: it raised AttributeError, which disabled AMDA when it started."""

    @data(*_USER_TREES)
    def test_only_the_failed_list_is_missing_and_the_user_is_told(self, failing):
        from speasy.core.inventory.indexes import SpeasyIndex
        root = SpeasyIndex(name="amda", provider="amda", uid="amda")
        root.TimeTables = SpeasyIndex(name="TimeTables", provider="amda", uid="TimeTables")
        root.Catalogs = SpeasyIndex(name="Catalogs", provider="amda", uid="Catalogs")
        # On AMDA's own class, below its per-user caches, so an earlier real list can't answer instead.
        getters = {name: mock.patch.object(type(spz.amda), name,
                                           lambda provider, xml=(None if name == failing else xml): xml)
                   for name, (xml, _) in _USER_TREES.items()}
        with mock.patch.object(spz.amda.client, "credential_are_valid", return_value=True), \
                getters["_get_user_timetables_tree"], getters["_get_user_catalogs_tree"], \
                getters["_get_derived_parameter_tree"], getters["_get_private_parameter_tree"], \
                self.assertWarnsRegex(UserWarning, r"could not be downloaded.*spz\.update_inventories\(\)"):
            spz.amda.build_private_inventory(root)
        nodes = _user_tree_nodes(root)
        missing = _USER_TREES[failing][1]
        self.assertIsNone(nodes.pop(missing))
        for name, node in nodes.items():
            with self.subTest(node=name):
                self.assertIsNotNone(node)


class FailedRequestsSayWhy(unittest.TestCase):
    """AMDA failures used to be logged at debug level only, so a FailedChunkedRequest came with no reason."""
    start, stop = datetime(2020, 1, 1, tzinfo=timezone.utc), datetime(2020, 1, 1, 1, tzinfo=timezone.utc)

    def test_no_result_file(self):
        with mock.patch.object(spz.amda.client, "get_parameter", return_value=None), \
                self.assertLogs("speasy.core.impex", level="WARNING") as logs:
            self.assertIsNone(spz.amda._dl_parameter_chunk(self.start, self.stop, "imf"))
        self.assertRegex("\n".join(logs.output), r"amda.*no result file for imf")

    def test_unreadable_result_file(self):
        with mock.patch.object(spz.amda.client, "get_parameter", return_value="https://amda/result.cdf"), \
                mock.patch.object(spz.amda, "_load_result_file", return_value={"imf": None}), \
                self.assertLogs("speasy.core.impex", level="WARNING") as logs:
            self.assertIsNone(spz.amda._dl_parameter_chunk(self.start, self.stop, "imf"))
        self.assertRegex("\n".join(logs.output), r"amda.*result file https://amda/result.cdf for imf could not be read")


class PublicProductsRequests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if has_amda_creds():
            spz.amda.reset_credentials()

    @classmethod
    def tearDownClass(cls):
        if has_amda_creds():
            spz.amda.reset_credentials(spz.config.amda.username(), spz.config.amda.password())

    def test_get_variable(self):
        start_date = datetime(2006, 1, 8, 1, 0, 0, tzinfo=timezone.utc)
        stop_date = datetime(2006, 1, 8, 1, 0, 10, tzinfo=timezone.utc)
        parameter_id = "c1_b_gsm"
        result = spz.amda.get_parameter(parameter_id, start_date, stop_date, disable_proxy=True, disable_cache=True)
        self.assertIsNotNone(result)
        start_date = datetime(2016, 1, 8, 1, 0, 0, tzinfo=timezone.utc)
        stop_date = datetime(2016, 1, 8, 1, 0, 10, tzinfo=timezone.utc)
        parameter_id = "c1_hia_prest"
        result = spz.amda.get_parameter(parameter_id, start_date, stop_date, disable_proxy=True, disable_cache=True)
        self.assertIsNotNone(result)

    def test_get_variable_over_midnight(self):
        start_date = datetime(2006, 1, 8, 23, 30, 0, tzinfo=timezone.utc)
        stop_date = datetime(2006, 1, 9, 0, 30, 0, tzinfo=timezone.utc)
        parameter_id = "c1_b_gsm"
        result = spz.amda.get_parameter(parameter_id, start_date, stop_date, disable_proxy=True, disable_cache=True)
        self.assertIsNotNone(result)

    def test_get_variable_long_request(self):
        if "SPEASY_LONG_TESTS" not in os.environ:
            self.skipTest("Long tests disabled")
        else:
            self.skipTest("Long tests not implemented")

    def test_returns_none_for_a_request_outside_of_range(self):
        with self.assertLogs('speasy.core.dataprovider', level='WARNING') as cm:
            start_date = datetime(1999, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
            stop_date = datetime(1999, 1, 30, 0, 0, 0, tzinfo=timezone.utc)
            parameter_id = "mms1_b_gse"
            result = spz.amda.get_parameter(parameter_id, start_date, stop_date, disable_proxy=True, disable_cache=True)
            self.assertIsNone(result)
            self.assertTrue(
                any(["outside of its definition range" in line for line in cm.output]))

    def test_get_product_range(self):
        param_range = spz.amda.parameter_range(spz.amda.list_parameters()[0])
        self.assertIsNotNone(param_range)
        dataset_range = spz.amda.dataset_range(spz.amda.list_datasets()[0])
        self.assertIsNotNone(dataset_range)

    def test_list_parameters(self):
        result = spz.amda.list_parameters()
        self.assertTrue(len(result) != 0)

    def test_get_parameter(self):
        start, stop = datetime(2000, 1, 1), datetime(2000, 1, 2)
        r = spz.amda.get_parameter("imf", start, stop, disable_cache=True)
        self.assertIsNotNone(r)

    def test_get_parameter_as_cdf(self):
        start, stop = datetime(2000, 1, 1), datetime(2000, 1, 2)
        r: SpeasyVariable = spz.amda.get_parameter("imf", start, stop, disable_cache=True, disable_proxy=True,
                                                   output_format="CDF_ISTP")
        self.assertEqual(r.name, "imf")
        self.assertEqual(r.columns, ['bx', 'by', 'bz'])
        self.assertEqual(r.unit, "nT")
        self.assertIsNotNone(r)

    def test_get_templated_parameter(self):
        start_date = datetime(2023, 1, 4, 7, 51, 0, tzinfo=timezone.utc)
        stop_date = datetime(2023, 1, 4, 7, 52, 00, tzinfo=timezone.utc)
        parameter_id = "jedi_i90_flux"
        with self.assertWarnsRegex(Warning, 'Argument .* is not provided, using default value'):
            spz.amda.get_parameter(parameter_id, start_date, stop_date, disable_proxy=True, disable_cache=True)
        with self.assertRaises(BadTemplateArgDefinition):
            spz.amda.get_parameter(parameter_id, start_date, stop_date, disable_proxy=True, disable_cache=True,
                                   product_inputs={'lookdir': "100"})
        result = spz.amda.get_parameter(parameter_id, start_date, stop_date, disable_proxy=True, disable_cache=True,
                                        product_inputs={'lookdir': "4"})
        self.assertIsNotNone(result)
        self.assertEqual(result.name, 'jedi_i90_flux_4')

    def test_get_predefined_templated_parameter(self):
        start_date = datetime(2024, 1, 1, 0, 0, 0, tzinfo=timezone.utc)
        stop_date = datetime(2024, 1, 1, 1, 0, 0, tzinfo=timezone.utc)
        parameter_id = "b_jrm33_con_60_1_juno_jup_xyz"
        result = spz.amda.get_parameter(parameter_id, start_date, stop_date, disable_proxy=True, disable_cache=True)
        self.assertIsNotNone(result)

    def test_list_datasets(self):
        result = spz.amda.list_datasets()
        self.assertTrue(len(result) != 0)

    def test_get_dataset(self):
        start, stop = datetime(2012, 1, 1), datetime(2012, 1, 1, 1)
        r = spz.amda.get_dataset("tao-ura-sw", start, stop, disable_cache=True)
        self.assertTrue(len(r) != 0)

    def test_list_timetables(self):
        result = spz.amda.list_timetables()
        self.assertTrue(len(result) != 0)

    def test_get_sharedtimeTable_0(self):
        r = spz.amda.get_timetable("sharedtimeTable_0")
        self.assertIsNotNone(r)

    def test_get_timetable_from_Index(self):
        r = spz.amda.get_timetable(spz.amda.list_timetables()[-1])
        self.assertIsNotNone(r)

    def test_get_catalog_from_Index(self):
        r = spz.amda.get_catalog(spz.amda.list_catalogs()[-1])
        self.assertIsNotNone(r)

    def test_get_multidimensional_data(self):
        for f in ("CDF_ISTP",):
            r = spz.amda.get_data("psp_spe_EvsE", "2021-07-30T00:00:00", "2021-07-30T00:05:00", output_format=f)
            self.assertIsNotNone(r)
            self.assertIsNotNone(r.values)

    def test_get_component_from_tree(self):
        component = spz.inventories.tree.amda.Parameters.ACE.MFI.ace_imf_all.imf.imf1
        imf = spz.get_data("amda/imf", "2020-01-01", "2020-01-01T01")
        by = spz.get_data(component, "2020-01-01", "2020-01-01T01")
        self.assertEqual(by.columns, ["by"])
        np.testing.assert_array_equal(by.values[:, 0], imf["by"].values[:, 0])

    def test_get_component_from_spectrogram(self):
        r = spz.get_data("amda/stb_sit_1h_fefl(6)", "2013-02-08", "2013-02-09")
        self.assertEqual(r.values.shape[1], 1)

    def test_missing_result_file_says_it_is_a_server_problem(self):
        # AMDA reported success for mms1_hpca_srvy_hefl but its result file was always 404
        missing = "https://amda.irap.omp.eu/data/WSRESULT/speasy_test_missing_file.cdf"
        with mock.patch.object(spz.amda.client, "get_parameter", return_value=missing):
            with self.assertRaisesRegex(OSError, r"amda computed imf but its result file.*report it"):
                spz.amda.get_parameter("imf", "2020-01-01", "2020-01-01T00:10:00",
                                       disable_cache=True, disable_proxy=True)

    def test_get_private_parameters(self):
        with self.assertRaises(AttributeError):
            index = spz.inventories.tree.amda.PrivateParameters
        with self.assertRaises(AttributeError):
            index = spz.inventories.tree.amda.Parameters.ACE.MFI.spz_ci_private.spz_ciprivate_imf
        with self.assertRaises(ValueError):
            spz.amda.get_data("spz_ciprivate_imf", start_time="2008-01-01", stop_time="2008-01-01T01:00:00")


class PrivateProductsRequests(unittest.TestCase):
    def setUp(self):
        if not has_amda_creds():
            self.skipTest("Missing AMDA_Webservice credentials")
        spz.amda.reset_credentials(spz.config.amda.username(), spz.config.amda.password())

    def tearDown(self):
        pass

    def test_list_user_timetables(self):
        result = spz.amda.list_user_timetables()
        self.assertTrue(len(result) != 0)

    def test_list_user_parameters(self):
        result = spz.amda.list_user_parameters()
        self.assertTrue(len(result) != 0)

    def test_list_user_catalogs(self):
        result = spz.amda.list_user_catalogs()
        self.assertTrue(len(result) != 0)

    def test_get_user_timetables(self):
        result = spz.amda.get_user_timetable(spz.amda.list_user_timetables()[0])
        self.assertIsNotNone(result)
        self.assertTrue(len(result) != 0)

    def test_get_user_parameters(self):
        for method in (spz.amda.get_user_parameter, spz.amda.get_data):
            result = method(spz.amda.list_user_parameters()[0], start_time="2016-06-01",
                            stop_time="2016-06-01T12:00:00")
            self.assertIsNotNone(result)
            self.assertTrue(len(result) != 0)

    def test_get_user_catalogs(self):
        result = spz.amda.get_user_catalog(spz.amda.list_user_catalogs()[0])
        self.assertIsNotNone(result)
        self.assertTrue(len(result) != 0)

    # Private parameters are only visible to members of AMDA's spz_ci_private group: the CI account is one,
    # a developer's own account usually is not.
    @unittest.skipUnless(os.environ.get("GITHUB_ACTIONS") == "true", "needs the CI AMDA account (spz_ci_private group)")
    def test_get_private_parameters(self):
        with self.assertRaises(AttributeError):
            index = spz.inventories.tree.amda.Parameters.ACE.MFI.spz_ci_private.spz_ciprivate_imf
        self.assertIsNotNone(spz.inventories.tree.amda.PrivateParameters)
        self.assertIsNotNone(spz.inventories.tree.amda.PrivateParameters.ACE.MFI.spz_ci_private.spz_ciprivate_imf)
        result =  spz.amda.get_data("spz_ciprivate_imf", start_time="2008-01-01", stop_time="2008-01-01T01:00:00")
        self.assertIsNotNone(result)
        self.assertTrue(len(result) != 0)



@ddt
class AMDAModule(unittest.TestCase):
    def setUp(self):
        pass

    def tearDown(self):
        pass

    def test_load_obs_datatree(self):
        with open(os.path.normpath(f'{_HERE_}/resources/obsdatatree.xml')) as obs_xml:
            flat_inventories.amda.parameters.clear()
            flat_inventories.amda.datasets.clear()
            root = ImpexXMLParser.parse(obs_xml.read(), is_public=True, provider_name='amda')
            flat_inventories.amda.update(root)
            self.assertIsNotNone(root)
            # grep -o -i '<parameter ' obsdatatree.xml | wc -l
            self.assertEqual(len(spz.amda.list_parameters()), 5420)
            # grep -o -i '<dataset ' obsdatatree.xml | wc -l
            self.assertEqual(len(spz.amda.list_datasets()), 1046)
        spz.update_inventories()

    @data(
        (spz.amda.list_catalogs()[-1], ImpexProductType.CATALOG),
        (to_xmlid(spz.amda.list_catalogs()[-1]), ImpexProductType.CATALOG),
        (spz.amda.list_timetables()[-1], ImpexProductType.TIMETABLE),
        (to_xmlid(spz.amda.list_timetables()[-1]), ImpexProductType.TIMETABLE),
        (spz.amda.list_datasets()[-1], ImpexProductType.DATASET),
        (to_xmlid(spz.amda.list_datasets()[-1]), ImpexProductType.DATASET),
        (spz.inventories.data_tree.amda.Parameters.ACE.Ephemeris.ace_orb_all.ace_xyz_gse.ace_xyz_gse0,
         ImpexProductType.COMPONENT),
        (to_xmlid(spz.inventories.data_tree.amda.Parameters.ACE.Ephemeris.ace_orb_all.ace_xyz_gse.ace_xyz_gse0),
         ImpexProductType.COMPONENT),
        ('this xml id is unlikely to exist', ImpexProductType.UNKNOWN),
        (spz.inventories.data_tree.amda.Parameters.ACE, ImpexProductType.UNKNOWN)
    )
    @unpack
    def test_returns_product_type_from_either_id_or_index(self, index, expexted_type):
        result_type = spz.amda.product_type(index)
        self.assertEqual(result_type, expexted_type)

    @data({'sampling': '1'},
          {'unknown_arg': 10})
    def test_raises_if_user_passes_unexpected_kwargs_to_get_data(self, kwargs):
        with self.assertRaises(TypeError):
            spz.get_data('amda/c1_b_gsm', "2018-01-01", "2018-01-02", **kwargs)
        with self.assertRaises(TypeError):
            spz.amda.get_data('c1_b_gsm', "2018-01-01", "2018-01-02", **kwargs)

    def test_raises_if_user_passes_unknown_product_kwargs_to_get_data(self):
        with self.assertRaises(ValueError):
            spz.get_data('amda/This_product_does_not_exist')
        with self.assertRaises(ValueError):
            spz.get_data('amda/This_product_does_not_exist', "2018-01-01", "2018-01-02")

    def test_non_regression_CDF_ISTP_with_proxy_and_config(self):
        ref = spz.get_data(spz.inventories.tree.amda.Parameters.MMS.MMS1.FPI.fast_mode.mms1_fpi_dismoms.mms1_dis_omni,
                           "2021-06-01", "2021-06-08T02", output_format='CDF_ISTP')
        with mock.patch.dict(os.environ, {amda_cfg.output_format.env_var_name: 'CDF_ISTP'}):
            var = spz.get_data(
                spz.inventories.tree.amda.Parameters.MMS.MMS1.FPI.fast_mode.mms1_fpi_dismoms.mms1_dis_omni,
                "2021-06-01", "2021-06-08T02")
        self.assertEqual(len(ref.axes), 2)
        self.assertEqual(len(var.axes), 2)
        # AMDA pads the gap before the first sample with an all-NaN row
        self.assertTrue(np.array_equal(var.axes[1].values, ref.axes[1].values, equal_nan=True))


if __name__ == '__main__':
    unittest.main()
