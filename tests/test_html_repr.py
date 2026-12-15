import unittest
from datetime import datetime

import numpy as np

import os
from unittest.mock import patch

from speasy import config
from speasy.core import epoch_to_datetime64
from speasy.core.datetime_range import DateTimeRange
from speasy.core.hapi.inventory import HapiDatasetIndex
from speasy.core.inventory.indexes import DatasetIndex, ParameterIndex, SpeasyIndex
from speasy.products.catalog import Catalog, Event
from speasy.products.dataset import Dataset
from speasy.products.timetable import TimeTable
from speasy.products.variable import DataContainer, SpeasyVariable, VariableTimeAxis


def make_var(n=10, name="b", meta=None):
    time = epoch_to_datetime64(np.arange(n, dtype=float))
    return SpeasyVariable(axes=[VariableTimeAxis(values=time)],
                          values=DataContainer(values=np.zeros((n, 3)), name=name, is_time_dependent=True,
                                               meta={"UNITS": "nT", "CATDESC": "<b>field</b>"} if meta is None else meta),
                          columns=["bx", "by", "bz"])


def make_catalog(n=3):
    return Catalog(name="cat", meta={"author": "me"},
                   events=[Event(datetime(2020, 1, 1 + i), datetime(2020, 1, 2 + i), meta={"kind": f"k{i}"})
                           for i in range(n)])


def make_timetable(n=3):
    return TimeTable(name="tt", dt_ranges=[DateTimeRange(datetime(2020, 1, 1 + i), datetime(2020, 1, 2 + i))
                                           for i in range(n)])


def make_dataset_index():
    ds = DatasetIndex(name="ds", provider="cda", uid="ds_uid", meta={"description": "a <dataset>"})
    ds.__dict__["p1"] = ParameterIndex(name="p1", provider="cda", uid="ds_uid/p1", meta={"units": "nT"})
    return ds


class VariableHtml(unittest.TestCase):
    def test_shows_the_summary(self):
        html = make_var()._repr_html_()
        for expected in ("SpeasyVariable", "b", "(10, 3)", "nT", "bx", "1970-01-01"):
            self.assertIn(expected, html)

    def test_puts_meta_in_a_collapsed_section_and_escapes_it(self):
        html = make_var()._repr_html_()
        self.assertIn("<details", html)
        self.assertIn("CATDESC", html)
        self.assertIn("&lt;b&gt;field&lt;/b&gt;", html)
        self.assertNotIn("<b>field</b>", html)

    def test_empty_variable_has_no_time_range(self):
        html = make_var(n=0)._repr_html_()
        self.assertIn("(0, 3)", html)


class DatasetRepr(unittest.TestCase):
    def setUp(self):
        self.ds = Dataset(name="ds", variables={"v1": make_var(name="v1"), "v2": make_var(name="v2", n=5)},
                          meta={"source": "x"})

    def test_text_is_one_well_formed_line(self):
        text = repr(self.ds)
        self.assertNotIn("\n", text)
        self.assertTrue(text.startswith("<Dataset: ds"))
        self.assertTrue(text.endswith(">"))
        self.assertIn("['v1', 'v2']", text)

    def test_html_lists_each_variable_with_its_shape(self):
        html = self.ds._repr_html_()
        for expected in ("Dataset", "v1", "(10, 3)", "v2", "(5, 3)", "source"):
            self.assertIn(expected, html)


class CatalogRepr(unittest.TestCase):
    def test_text_gives_the_event_count(self):
        self.assertEqual(repr(make_catalog()), "<Catalog: cat | 3 events>")

    def test_html_shows_events_and_meta(self):
        html = make_catalog()._repr_html_()
        for expected in ("Catalog", "cat", "3", "2020-01-01", "2020-01-04", "kind", "k2", "author"):
            self.assertIn(expected, html)

    def test_hides_speasy_internal_meta(self):
        catalog = Catalog(name="cat", meta={"__spz_uid__": "secret_uid", "author": "me"}, events=[])
        html = catalog._repr_html_()
        self.assertIn("author", html)
        self.assertNotIn("__spz_uid__", html)

    def test_empty_catalog(self):
        self.assertIn("0", Catalog(name="empty", events=[])._repr_html_())


class TimeTableRepr(unittest.TestCase):
    def test_text_gives_the_range_count(self):
        self.assertEqual(repr(make_timetable()), "<TimeTable: tt | 3 ranges>")

    def test_html_shows_ranges(self):
        html = make_timetable()._repr_html_()
        for expected in ("TimeTable", "tt", "2020-01-01", "2020-01-04"):
            self.assertIn(expected, html)


class IndexHtml(unittest.TestCase):
    def test_shows_identity_meta_and_children(self):
        html = make_dataset_index()._repr_html_()
        for expected in ("DatasetIndex", "ds", "cda", "ds_uid", "description", "&lt;dataset&gt;", "p1",
                         "ParameterIndex"):
            self.assertIn(expected, html)

    def test_text_repr_is_unchanged(self):
        self.assertEqual(repr(make_dataset_index()), "<DatasetIndex: ds>")

    def test_long_child_lists_are_cut(self):
        folder = SpeasyIndex(name="root", provider="cda", uid="root")
        for i in range(500):
            folder.__dict__[f"c{i}"] = SpeasyIndex(name=f"c{i}", provider="cda", uid=f"c{i}")
        html = folder._repr_html_()
        self.assertIn("500", html)
        self.assertNotIn(">c499<", html)

    def test_lazy_hapi_node_is_not_loaded(self):
        calls = []
        node = HapiDatasetIndex(name="lazy", provider="hapi", uid="lazy")
        previous, HapiDatasetIndex.loader = HapiDatasetIndex.loader, calls.append
        try:
            node._repr_html_()
        finally:
            HapiDatasetIndex.loader = previous
        self.assertEqual(calls, [])


@patch.dict(os.environ, {"SPEASY_AMDA_PASSWORD": "hunter2", "SPEASY_AMDA_USERNAME": "bob"})
class ConfigRepr(unittest.TestCase):
    def test_text_never_shows_a_password(self):
        self.assertNotIn("hunter2", repr(config.amda.password))
        self.assertNotIn("hunter2", repr(config.amda))

    def test_section_html_has_a_row_per_entry(self):
        html = config.amda._repr_html_()
        for expected in ("AMDA", "username", "bob", "env", "SPEASY_AMDA_USERNAME", "password", "********"):
            self.assertIn(expected, html)
        self.assertNotIn("hunter2", html)

    def test_entry_html(self):
        html = config.amda.username._repr_html_()
        for expected in ("AMDA/username", "bob", "env", "SPEASY_AMDA_USERNAME"):
            self.assertIn(expected, html)
        self.assertNotIn("hunter2", config.amda.password._repr_html_())

    def test_the_config_module_itself_displays_every_section(self):
        html = config._repr_html_()
        for expected in ("amda.username", "proxy.enabled", config.SPEASY_CONFIG_FILE):
            self.assertIn(expected, html)
        self.assertNotIn("hunter2", html)


if __name__ == '__main__':
    unittest.main()
