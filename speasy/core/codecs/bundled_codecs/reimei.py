"""REIMEI (INDEX) Level-2 files, as JAXA DARTS serves them: ESA/ISA particles, orbit and GAS magnetic field.

ESA/ISA: an ASCII header in ``###`` sections (calibration tables, then ``###FORMAT``), then ``###DATA``: one block
per sweep, a ``yyyymmdd hh:mm:ss.ssss counter`` line followed by 32 lines, one per energy step, of
``total gomi ch00 … ch29`` counts. See https://github.com/SciQLop/speasy/issues/437.

Orbit: a header describing the columns, then one ``yyyymmdd hh:mm:ss.ssss`` line per second.

GAS (Geomagnetic Aspect Sensor): no header, ``yyyymmdd hh:mm:ss.ssss counter Bx By Bz`` lines. Nothing documents
the columns: they are nT in the satellite axes of the RE_ATT files, as IGRF rotated into those axes matches them.
"""
import io
import re
from typing import AnyStr, Callable, Dict, List, Mapping

import numpy as np

from speasy.core.codecs import Buffer, CodecInterface, register_codec
from speasy.products import DataContainer, SpeasyVariable, VariableAxis, VariableTimeAxis

from .istp import _resolve_url_type

_STEPS, _COLUMNS, _CHANNELS = 32, 32, 30
_BLOCK = 1 + _STEPS
_INVALID_AZIMUTH = 999.99
# the shape of the table rows; their values are read by splitting them
_CHANNEL_ROW = re.compile(r"^\d\d\s+-?[\d.]+\s+[\d.]+$")
_ENERGY_ROW = re.compile(r"^[0-9a-f]{2}(?:(?:\s+[\d.]+){4})?$")
_ACCUMULATION_TIME = re.compile(r"^dt:\s+([\d.eE+-]+)", re.MULTILINE)
_FLUX_UNITS = "cm^-2 s^-1 sr^-1 eV^-1"


def _text(file: Buffer | str | io.IOBase, cache_remote_files: bool) -> str | None:
    kind, content = _resolve_url_type(file, cache_remote_files=cache_remote_files)
    if content is not None and kind == "file":
        with open(content, "rb") as f:
            content = f.read()
    return None if content is None else content.decode("ascii", errors="replace")


def _not_reimei(missing: str, kind: str = "ESA/ISA") -> ValueError:
    return ValueError(f"This is not a REIMEI Level-2 {kind} file: no {missing} found")


def _table(header: List[str], heading: str, row: re.Pattern, size: int) -> List[re.Match]:
    start = next((i for i, line in enumerate(header) if line.startswith(heading)), None)
    rows = [] if start is None else [row.match(line.strip()) for line in header[start + 1:start + 1 + size]]
    if len(rows) < size or not all(rows):
        raise _not_reimei(f"table of {size} rows after a line starting with '{heading}'")
    return rows


def _column(rows: List[re.Match], index: int) -> np.ndarray:
    """The index-th field of each row, NaN where the row stops before it."""
    fields = [m.string.split() for m in rows]
    return np.array([float(f[index]) if len(f) > index else np.nan for f in fields])


def _energy_table(header: List[str]) -> tuple[np.ndarray, np.ndarray]:
    """Energies and efficiencies; steps 01 and 11 have neither: the high voltage is still ramping up there."""
    rows = _table(header, "Step Energy", _ENERGY_ROW, _STEPS)
    return _column(rows, 1), _column(rows, 2)


def _channel_table(header: List[str]) -> tuple[np.ndarray, np.ndarray]:
    """Azimuths and G-factors [cm^2 sr eV/eV]; unusable channels have neither (azimuth 999.99, G-factor 0)."""
    rows = _table(header, "CH  Az", _CHANNEL_ROW, _CHANNELS)
    azimuths, gfactors = _column(rows, 1), _column(rows, 2) / 1000.   # tabulated times 1000
    return np.where(azimuths == _INVALID_AZIMUTH, np.nan, azimuths), np.where(gfactors > 0, gfactors, np.nan)


def _accumulation_time(header: str) -> float:
    match = _ACCUMULATION_TIME.search(header)
    if match is None:
        raise _not_reimei("'dt:' accumulation time")
    return float(match.group(1))


def _times(lines: List[str]) -> np.ndarray:
    return np.array([f"{t[:4]}-{t[4:6]}-{t[6:8]}T{t[9:22]}" for t in lines], dtype="datetime64[ns]")


def _sweeps(data: List[str]) -> tuple[np.ndarray, np.ndarray]:
    """Times and counts of the complete sweeps; a last sweep cut short is dropped."""
    blocks = np.array(data[:len(data) // _BLOCK * _BLOCK]).reshape(-1, _BLOCK)
    counts = np.array(" ".join(blocks[:, 1:].ravel()).split(), dtype=np.int32)
    return _times(blocks[:, 0].tolist()), counts.reshape(len(blocks), _STEPS, _COLUMNS)


def _variable(times: np.ndarray, name: str, values: np.ndarray, meta: Dict, axes: List[VariableAxis] = (),
              columns: List[str] | None = None) -> SpeasyVariable:
    return SpeasyVariable(axes=[VariableTimeAxis(values=times)] + list(axes),
                          values=DataContainer(values=values, name=name, is_time_dependent=True, meta=meta),
                          columns=columns)


def _particles(text: str) -> Dict[str, SpeasyVariable]:
    header, marker, data = text.partition("###DATA")
    if not marker:
        raise _not_reimei("###DATA section")
    lines = header.splitlines()
    energies, efficiencies = _energy_table(lines)
    azimuths, gfactors = _channel_table(lines)
    dt = _accumulation_time(header)
    times, counts = _sweeps([line for line in data.splitlines() if line.strip()])
    energy = VariableAxis(values=energies, name="energy", meta={"UNITS": "eV", "CATDESC": "Energy step"})
    azimuth = VariableAxis(values=azimuths, name="azimuth",
                           meta={"UNITS": "deg", "CATDESC": "Channel azimuth in satellite coordinates"})
    channels = counts[:, :, 2:]
    flux = channels / (efficiencies[None, :, None] * gfactors[None, None, :] * energies[None, :, None] * dt)

    def counted(name: str, values: np.ndarray, axes: List[VariableAxis], description: str) -> SpeasyVariable:
        return _variable(times, name, values, {"UNITS": "counts", "CATDESC": description}, axes)

    return {"counts": counted("counts", channels, [energy, azimuth], "Counts per energy step and channel"),
            "flux": _variable(times, "flux", flux, {
                "UNITS": _FLUX_UNITS, "CATDESC": "Differential flux per energy step and channel, "
                                                 "J = C / (effi * Gfac * K * dt) with the file's calibration"},
                              [energy, azimuth]),
            "total": counted("total", counts[:, :, 0], [energy], "Total counts per energy step"),
            "gomi": counted("gomi", counts[:, :, 1], [energy], "'gomi' counts per energy step, as the file names them")}


# name: (columns of the file after date and time, column names, metadata)
_ORBIT = {
    "position": ([0, 1, 2], ["gdlat", "gdlon", "alt"],
                 {"UNITS": "deg, deg, km", "CATDESC": "Satellite location, Geodetic coordinates"}),
    "velocity": ([3, 4, 5], ["vx", "vy", "vz"],
                 {"UNITS": "km/s", "CATDESC": "Satellite velocity", "COORDINATE_SYSTEM": "GEI_J2000"}),
    "footprint": ([6, 7, 8], ["fgdlat", "fgdlon", "falt"],
                  {"UNITS": "deg, deg, km", "CATDESC": "Footprint location, Geodetic coordinates"}),
    "invlat": ([9], ["invlat"], {"UNITS": "deg", "CATDESC": "AACGM latitude"}),
    "mlt": ([10], ["mlt"], {"UNITS": "h", "CATDESC": "Magnetic local time"}),
}
_ORBIT_COLUMNS = 2 + 11


def _rows(lines: List[str], size: int) -> np.ndarray:
    """The lines of `size` fields starting with a yyyymmdd date, as an array of strings."""
    rows = [fields for fields in map(str.split, lines) if len(fields) == size and re.fullmatch(r"\d{8}", fields[0])]
    return np.array(rows, dtype=str).reshape(-1, size)


def _orbit(text: str) -> Dict[str, SpeasyVariable]:
    _, marker, data = text.partition("\nyyyymmdd")
    rows = _rows(data.splitlines()[1:], _ORBIT_COLUMNS)
    if not marker or not len(rows):
        raise _not_reimei("'yyyymmdd hh:mm:ss' column line followed by data", kind="orbit")
    times = _times([f"{date} {time}" for date, time in rows[:, :2]])
    values = rows[:, 2:].astype(float)
    return {name: _variable(times, name, values[:, columns], dict(meta), columns=names)
            for name, (columns, names, meta) in _ORBIT.items()}


def _gas(text: str) -> Dict[str, SpeasyVariable]:
    rows = _rows(text.splitlines(), 6)
    if not len(rows):
        raise _not_reimei("'yyyymmdd hh:mm:ss.ssss counter Bx By Bz' line", kind="GAS")
    times = _times([f"{date} {time}" for date, time in rows[:, :2]])
    return {"magnetic_field": _variable(times, "magnetic_field", rows[:, 3:].astype(float), {
        "UNITS": "nT", "CATDESC": "Magnetic field from the Geomagnetic Aspect Sensor (GAS)",
        "COORDINATE_SYSTEM": "satellite"}, columns=["Bx", "By", "Bz"])}


class _ReimeiCodec(CodecInterface):
    """Read-only codec for one kind of REIMEI Level-2 file: a parser and the variables it gives."""
    _parse: Callable[[str], Dict[str, SpeasyVariable]]
    _variables: List[str]
    _kind: str

    def load_variables(self, variables: List[AnyStr], file: Buffer | str | io.IOBase, cache_remote_files=True,
                       **kwargs) -> Mapping[AnyStr, SpeasyVariable | None] | None:
        text = _text(file, cache_remote_files)
        if text is None:
            return None
        parsed = type(self)._parse(text)
        return {name: parsed.get(name) for name in variables}

    def load_variable(self, variable: AnyStr, file: Buffer | str | io.IOBase, cache_remote_files=True,
                      **kwargs) -> SpeasyVariable | None:
        loaded = self.load_variables([variable], file, cache_remote_files)
        return loaded[variable] if loaded is not None else None

    def list_variables(self, file: Buffer | str | io.IOBase) -> List[str]:
        return list(self._variables)

    def save_variables(self, variables: List[SpeasyVariable], file: str | io.IOBase | None = None,
                       **kwargs) -> bool | Buffer:
        raise NotImplementedError(f"Speasy reads REIMEI Level-2 {self._kind} files but can't write them")

    @property
    def supported_extensions(self) -> List[str]:
        return []   # .L2 is far too generic to claim

    @property
    def supported_mimetypes(self) -> List[str]:
        return []


@register_codec
class ReimeiL2(_ReimeiCodec):
    """REIMEI (INDEX) Level-2 ESA and ISA particle files: counts, and the flux their header's calibration gives."""
    _parse = _particles
    _variables = ["counts", "flux", "total", "gomi"]
    _kind = "ESA/ISA"

    @property
    def name(self) -> str:
        return "reimei/l2"


@register_codec
class ReimeiOrbit(_ReimeiCodec):
    """REIMEI Level-2 orbit files: position, velocity, footprint, AACGM latitude and MLT."""
    _parse = _orbit
    _variables = list(_ORBIT)
    _kind = "orbit"

    @property
    def name(self) -> str:
        return "reimei/orbit"


@register_codec
class ReimeiGas(_ReimeiCodec):
    """REIMEI Level-2 GAS files: the magnetic field in the satellite axes."""
    _parse = _gas
    _variables = ["magnetic_field"]
    _kind = "GAS"

    @property
    def name(self) -> str:
        return "reimei/gas"
