from typing import List, AnyStr, Optional, Mapping, Tuple, Union
import io
import logging
from datetime import timedelta

import numpy as np
import pycdfpp
import pyistp

from speasy.core.codecs import CodecInterface, register_codec, Buffer
from speasy.core.cache import CacheCall
from speasy.products import SpeasyVariable, VariableAxis

import re

from . import _load_variable, _resolve_url_type, _simplify_shape, _list_variables, _axis_slot, _attributes_to_write

log = logging.getLogger(__name__)
_PTR_rx = re.compile(r".*_PTR(_\d+)?")
# Master/skeleton CDFs are versioned and change rarely; trust a cached copy
# for a week before re-checking, matching extract_from_master's retention
# (speasy/core/cdf/inventory_extractor.py) for the same kind of file.
_MASTER_CDF_MAX_AGE = timedelta(days=7)


def _load_variables(variables, file=None, buffer=None, master_file=None, master_buffer=None):
    istp_loader = pyistp.load(file=file, buffer=buffer, master_file=master_file, master_buffer=master_buffer)
    if istp_loader is not None:
        return {variable: _load_variable(istp_loader, variable) for variable in variables}
    return None


def _convert_attributes_to_variables(variable_name: str, attrs: Mapping, cdf: pycdfpp.CDF):
    clean_attrs = {}
    for name, attr_v in attrs.items():
        target_name = f"{variable_name}_{name}_{variable_name}"
        # A string already names a target, even when that variable is absent from the file.
        if _PTR_rx.match(name) and isinstance(attr_v, (list, tuple, np.ndarray)):
            if len(attr_v) == 0:  # the reader's value for a pointer without a target: a CDF can't hold it
                continue
            cdf.add_variable(
                name=target_name,
                values=attr_v
            )
            clean_attrs[name] = target_name
        elif isinstance(attr_v, list) and len(attr_v) == 1 and isinstance(attr_v[0], str):
            # the single-entry-list form CDF attributes arrive in (see scalar_meta in
            # data_containers.py); pycdfpp can only write a string as a scalar attribute, not as a
            # one-item list of strings, so unwrap it back before handing it off. Numeric single-entry
            # lists are left alone: pycdfpp needs those to stay list/array-shaped to infer a type.
            clean_attrs[name] = attr_v[0]
        else:
            clean_attrs[name] = attr_v
    return clean_attrs


def _write_axis(ax: VariableAxis, name: str, cdf: pycdfpp.CDF, compress_variables=False,
                time_axis_name: Optional[str] = None) -> bool:
    data_type = None
    if ax.values.dtype == np.dtype("datetime64[ns]"):
        data_type = pycdfpp.DataType.CDF_TIME_TT2000
    attributes = dict(ax.meta or {})
    if time_axis_name is not None and ax.is_time_dependent:
        # this is how the reader tells a record varying axis from a fixed one, and without it a
        # grid spanning every dimension comes back time independent and then matches none of them
        attributes["DEPEND_0"] = time_axis_name
    cdf.add_variable(
        name=name,
        values=_simplify_shape(ax.values),
        data_type=data_type,
        attributes=_convert_attributes_to_variables(variable_name=name, attrs=attributes, cdf=cdf) if attributes else None,
        compression=pycdfpp.CompressionType.gzip_compression if compress_variables else pycdfpp.CompressionType.no_compression
    )
    return True


def _save_axis(ax: VariableAxis, cdf: pycdfpp.CDF, saved_axes: List[Tuple[VariableAxis, str]],
               compress_variables: bool, time_axis_name: Optional[str]) -> str:
    name, to_write = _axis_slot(ax, saved_axes, taken=cdf)
    if to_write:
        _write_axis(ax, name, cdf, compress_variables, time_axis_name=time_axis_name)
    return name


def _write_variable(v: SpeasyVariable, cdf: pycdfpp.CDF, saved_axes: List[Tuple[VariableAxis, str]],
                    compress_variables=False) -> None:
    axis_names = []
    for index, ax in enumerate(v.axes):
        axis_names.append(_save_axis(ax, cdf, saved_axes, compress_variables,
                                     time_axis_name=axis_names[0] if index else None))
    depends = {f"DEPEND_{index}": name for index, name in enumerate(axis_names)}
    attributes = {**_attributes_to_write(v), **depends}
    cdf.add_variable(
        name=v.name,
        values=_simplify_shape(v.values),
        attributes=_convert_attributes_to_variables(variable_name=v.name, attrs=attributes, cdf=cdf),
        compression=pycdfpp.CompressionType.gzip_compression if compress_variables else pycdfpp.CompressionType.no_compression
    )


@register_codec
class IstpCdf(CodecInterface):
    """Codec for ISTP CDF files. This codec is a wrapper around PyISTP library. It supports some variations around the ISTP standard."""

    def load_variables(self,
                       variables: List[AnyStr],
                       file: Union[Buffer, str, io.IOBase],
                       cache_remote_files=True,
                       master_cdf_url: Optional[Union[Buffer, str, io.IOBase]] = None,
                       **kwargs
                       ) -> Optional[Mapping[AnyStr, SpeasyVariable]]:
        kwargs["variables"] = variables
        kwargs.update((_resolve_url_type(file, prefix="", cache_remote_files=cache_remote_files),
                       _resolve_url_type(master_cdf_url, prefix="master_", cache_remote_files=cache_remote_files,
                                         max_age=_MASTER_CDF_MAX_AGE)))
        return _load_variables(**kwargs)

    @CacheCall(cache_retention=timedelta(seconds=120), is_pure=True)
    def load_variable(self,
                      variable: AnyStr, file: Union[Buffer, str, io.IOBase],
                      cache_remote_files=True,
                      master_cdf_url: Optional[Union[Buffer, str, io.IOBase]] = None,
                      **kwargs
                      ) -> Optional[SpeasyVariable]:
        r = self.load_variables(variables=[variable], file=file, master_cdf_url=master_cdf_url,
                                cache_remote_files=cache_remote_files, **kwargs)
        if r is not None:
            return r.get(variable)
        return None

    def save_variables(self,
                       variables: List[SpeasyVariable],
                       file: Optional[Union[str, io.IOBase]] = None,
                       compress_variables=False,
                       **kwargs
                       ) -> Union[bool, Buffer]:
        cdf = pycdfpp.CDF()
        axes = []
        for variable in variables:
            if not isinstance(variable, SpeasyVariable):
                raise ValueError(f"Expected SpeasyVariable, got {type(variable)}")
            _write_variable(variable, cdf, axes, compress_variables)
        if type(file) is str:
            pycdfpp.save(cdf, file)
            return True
        elif isinstance(file, io.IOBase):
            file.write(pycdfpp.save(cdf))
            return True
        elif file is None:
            return memoryview(pycdfpp.save(cdf))
        return False

    def list_variables(self, file: Union[Buffer, str, io.IOBase]) -> List[str]:
        return _list_variables(file)

    @property
    def supported_extensions(self) -> List[str]:
        return ["cdf"]

    @property
    def supported_mimetypes(self) -> List[str]:
        return ["application/x-cdf"]

    @property
    def name(self) -> str:
        return self.__class__.__name__
