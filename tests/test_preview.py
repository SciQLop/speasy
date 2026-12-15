import base64
import re
import struct
import unittest
import zlib

import numpy as np

from speasy.core import epoch_to_datetime64
from speasy.plotting.preview import heatmap_html, sparkline_svg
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

    def test_spectrograms_get_a_heatmap_instead(self):
        html = make_var(meta={"DISPLAY_TYPE": "spectrogram"})._repr_html_()
        self.assertNotIn("<svg", html)
        self.assertIn("data:image/png;base64", html)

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
        self.assertIn("data:image/png;base64", var._repr_html_())

    def test_3d_data_gets_nothing(self):
        n = 10
        var = SpeasyVariable(axes=[VariableTimeAxis(values=epoch_to_datetime64(np.arange(n, dtype=float))),
                                   VariableAxis(name="energy", values=np.arange(4.)),
                                   VariableAxis(name="angle", values=np.arange(3.))],
                             values=DataContainer(values=np.ones((n, 4, 3)), name="dist", is_time_dependent=True),
                             columns=[])
        html = var._repr_html_()
        self.assertNotIn("<svg", html)
        self.assertNotIn("data:image/png", html)


def png_chunks(data):
    position = 8
    while position < len(data):
        length, kind = struct.unpack(">I4s", data[position:position + 8])
        yield kind, data[position + 8:position + 8 + length]
        position += length + 12


def decode_png(html):
    """RGBA pixels of the 8-bit palette PNG this module writes (filter 0 on every row)."""
    data = base64.b64decode(re.search(r"data:image/png;base64,([A-Za-z0-9+/=]+)", html).group(1))
    chunks = dict(png_chunks(data))
    width, height = struct.unpack(">II", chunks[b"IHDR"][:8])
    palette = np.frombuffer(chunks[b"PLTE"], dtype=np.uint8).reshape(-1, 3)
    alpha = np.full(len(palette), 255, dtype=np.uint8)
    alpha[:len(chunks[b"tRNS"])] = np.frombuffer(chunks[b"tRNS"], dtype=np.uint8)
    raw = zlib.decompress(chunks[b"IDAT"])
    indices = np.frombuffer(b"".join(raw[r * (width + 1) + 1:(r + 1) * (width + 1)] for r in range(height)),
                            dtype=np.uint8).reshape(height, width)
    return np.dstack([palette[indices], alpha[indices]])


class Heatmap(unittest.TestCase):
    def setUp(self):
        self.energies = np.array([10., 100., 1000., 10000.])

    def test_is_a_full_size_image(self):
        pixels = decode_png(heatmap_html(seconds(*range(100)), np.random.rand(100, 4) + 1, self.energies))
        self.assertEqual(pixels.shape, (60, 300, 4))
        self.assertTrue((pixels[..., 3] == 255).all())

    def test_sparse_samples_fill_the_width(self):
        pixels = decode_png(heatmap_html(seconds(*range(10)), np.ones((10, 4)), self.energies))
        self.assertTrue((pixels[..., 3] == 255).all())

    def test_a_time_gap_stays_transparent(self):
        t = seconds(*range(50), *range(500, 550))
        pixels = decode_png(heatmap_html(t, np.ones((100, 4)), self.energies))
        self.assertTrue((pixels[:, 150, 3] == 0).all())
        self.assertTrue((pixels[:, 5, 3] == 255).all())

    def test_higher_axis_values_are_on_top(self):
        values = np.tile(np.arange(1., 5.), (20, 1))
        for axis in (self.energies, self.energies[::-1].copy()):
            pixels = decode_png(heatmap_html(seconds(*range(20)), values if axis[0] < axis[-1] else values[:, ::-1],
                                             axis))
            top, bottom = pixels[0, 0, :3].astype(int).sum(), pixels[-1, 0, :3].astype(int).sum()
            self.assertGreater(top, bottom)

    def test_time_dependent_axis(self):
        axis = np.tile(self.energies, (20, 1))
        self.assertIn("data:image/png", heatmap_html(seconds(*range(20)), np.ones((20, 4)), axis))

    def test_log_scale_ignores_non_positive_values_and_says_so(self):
        values = np.array([[-1., 0., 10., 1000.]] * 5)
        html = heatmap_html(seconds(*range(5)), values, self.energies, log=True)
        self.assertIn("1e+03", html)
        self.assertIn("log", html)

    def test_a_few_outliers_do_not_set_the_colour_range(self):
        values = np.random.uniform(1., 2., (1000, 32))
        values[500, 3] = 1e30
        html = heatmap_html(seconds(*range(1000)), values, np.arange(1., 33.))
        range_label = html[html.index("/>", html.index("<img")):]
        self.assertNotIn("e+", range_label)

    def test_nothing_to_draw(self):
        t = seconds(0, 1)
        self.assertEqual(heatmap_html(t, np.full((2, 4), np.nan), self.energies), "")
        self.assertEqual(heatmap_html(seconds(0), np.ones((1, 4)), self.energies), "")
        self.assertEqual(heatmap_html(t, np.ones((2, 4, 2)), self.energies), "")

    def test_output_size_does_not_grow_with_the_data(self):
        n = 200_000
        html = heatmap_html(seconds(*range(n)), np.random.rand(n, 32) + 1, np.arange(1., 33.), log=True)
        self.assertLess(len(html), 120_000)


if __name__ == '__main__':
    unittest.main()
