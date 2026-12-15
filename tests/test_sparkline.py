import re
import unittest

import numpy as np

from speasy.core import epoch_to_datetime64
from speasy.plotting.sparkline import sparkline_svg
from speasy.products.variable import DataContainer, SpeasyVariable, VariableAxis, VariableTimeAxis


def seconds(*values):
    return epoch_to_datetime64(np.asarray(values, dtype=float))


def segments(svg):
    return len(re.findall(r"M\d", svg))


class Sparkline(unittest.TestCase):
    def test_draws_one_line_per_column_named_by_its_label(self):
        t = seconds(*range(10))
        svg = sparkline_svg(t, np.random.rand(10, 3), labels=["bx", "by", "bz"])
        self.assertIn("<svg", svg)
        self.assertEqual(svg.count("<path"), 3)
        for label in ("bx", "by", "bz"):
            self.assertIn(f"<title>{label}</title>", svg)

    def test_a_time_gap_breaks_the_line(self):
        t = seconds(*range(10), *range(100, 110))
        self.assertEqual(segments(sparkline_svg(t, np.ones(20))), 2)

    def test_a_run_of_nan_breaks_the_line(self):
        values = np.ones(300)
        values[100:150] = np.nan
        self.assertEqual(segments(sparkline_svg(seconds(*range(300)), values)), 2)

    def test_regular_data_is_one_line(self):
        for n in (5, 300, 100_000):
            self.assertEqual(segments(sparkline_svg(seconds(*range(n)), np.sin(np.arange(n)))), 1, n)

    def test_output_size_does_not_grow_with_the_data(self):
        n = 1_000_000
        svg = sparkline_svg(seconds(*range(n)), np.random.rand(n, 3))
        self.assertLess(len(svg), 30_000)

    def test_a_spike_survives_the_reduction(self):
        n = 100_000
        values = np.zeros(n)
        values[n // 2] = 1000.
        self.assertIn("1e+03", sparkline_svg(seconds(*range(n)), values))

    def test_nothing_to_draw(self):
        cases = {
            "all nan": (seconds(0, 1), np.full(2, np.nan)),
            "one sample": (seconds(0), np.ones(1)),
            "no sample": (seconds(), np.ones(0)),
            "text": (seconds(0, 1), np.array(["a", "b"])),
            "too many columns": (seconds(0, 1), np.ones((2, 32))),
            "3d": (seconds(0, 1), np.ones((2, 2, 2))),
        }
        for name, (t, values) in cases.items():
            self.assertEqual(sparkline_svg(t, values), "", name)

    def test_constant_values(self):
        self.assertIn("<path", sparkline_svg(seconds(0, 1, 2), np.full(3, 7.)))

    def test_log_scale_ignores_non_positive_values(self):
        svg = sparkline_svg(seconds(0, 1, 2, 3), np.array([-1., 0., 10., 1000.]), log=True)
        self.assertIn("1e+03", svg)
        self.assertIn("10", svg)
        self.assertIn("log", svg)


def make_var(meta=None, n=50, values=None):
    time = epoch_to_datetime64(np.arange(n, dtype=float))
    return SpeasyVariable(axes=[VariableTimeAxis(values=time)],
                          values=DataContainer(values=np.random.rand(n, 3) if values is None else values, name="b",
                                               is_time_dependent=True, meta=meta or {}),
                          columns=["bx", "by", "bz"])


class VariableThumbnail(unittest.TestCase):
    def test_time_series_get_a_thumbnail(self):
        self.assertIn("<svg", make_var()._repr_html_())

    def test_spectrograms_do_not(self):
        self.assertNotIn("<svg", make_var(meta={"DISPLAY_TYPE": "spectrogram"})._repr_html_())

    def test_fill_values_are_not_drawn(self):
        values = np.ones((50, 3))
        values[10] = -1e31
        html = make_var(meta={"FILLVAL": -1e31}, values=values)._repr_html_()
        thumbnail = html[html.index("<svg"):html.index("<details")]
        self.assertNotIn("-1e+31", thumbnail)

    def test_empty_variable(self):
        self.assertNotIn("<svg", make_var(n=0, values=np.ones((0, 3)))._repr_html_())

    def test_spectrogram_without_display_type(self):
        n = 10
        var = SpeasyVariable(axes=[VariableTimeAxis(values=epoch_to_datetime64(np.arange(n, dtype=float))),
                                   VariableAxis(name="energy", values=np.arange(4.), meta={"UNITS": "eV"})],
                             values=DataContainer(values=np.ones((n, 4)), name="flux", is_time_dependent=True),
                             columns=[])
        self.assertNotIn("<svg", var._repr_html_())


if __name__ == '__main__':
    unittest.main()
