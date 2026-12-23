"""Loading these libraries takes most of the time and memory of `import speasy`, and many programs never use them."""
import subprocess
import sys
from importlib.util import find_spec

import pytest

HEAVY = ("matplotlib", "pandas", "astropy", "netCDF4", "xarray", "scipy")


def _loaded_after(code: str) -> set:
    report = f"\nimport sys; print('loaded:', *[m for m in {HEAVY} if m in sys.modules])"
    out = subprocess.run([sys.executable, "-c", code + report], capture_output=True, text=True, check=True).stdout
    return set(out.splitlines()[-1].split()[1:])


VARIABLE = """
import numpy as np
from speasy.products.variable import SpeasyVariable, DataContainer, VariableTimeAxis
time = np.arange(0, 10, dtype='datetime64[s]').astype('datetime64[ns]')
v = SpeasyVariable(axes=[VariableTimeAxis(values=time)], values=DataContainer(np.arange(10.), meta={'UNITS': 'nT'}),
                   columns=['a'])
"""


@pytest.mark.parametrize("code", [
    "import speasy",
    VARIABLE + "(v * 2)[2:5]; v.unit; np.sum(v); v._repr_html_()",
], ids=["import", "variable"])
def test_heavy_libraries_are_not_loaded(code):
    assert _loaded_after(code) == set()


@pytest.mark.parametrize("code, library", [
    ("v.to_dataframe()", "pandas"),
    ("v.to_astropy_table()", "astropy"),
    ("v.unit_applied()", "astropy"),
    ("import matplotlib; matplotlib.use('agg'); v.plot()", "matplotlib"),
])
def test_they_load_on_first_use(code, library):
    assert library in _loaded_after(VARIABLE + code)


def test_the_netcdf_codec_is_available_without_loading_netcdf4():
    if find_spec("netCDF4") is None:
        pytest.skip("netCDF4 is not installed")
    assert _loaded_after("from speasy.core.codecs import get_codec\n"
                         "assert get_codec('application/x-netcdf') is not None") == set()
