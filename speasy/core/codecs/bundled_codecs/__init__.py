from importlib.util import find_spec

from .istp.cdf import IstpCdf  # noqa: F401
if find_spec("netCDF4") is not None:  # there is no wheel for WASM/Pyodide. Not imported here: it is slow to load
    from .istp.netcdf import IstpNetCDF  # noqa: F401
from .hapi.csv import HapiCsv  # noqa: F401
from .hapi.binary import HapiBinary  # noqa: F401
from .cef import Cef  # noqa: F401
from .reimei import ReimeiGas, ReimeiL2, ReimeiOrbit  # noqa: F401
