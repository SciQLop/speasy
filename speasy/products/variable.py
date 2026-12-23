from copy import deepcopy
from dataclasses import dataclass, field
from datetime import timedelta
from typing import TYPE_CHECKING, Dict, Iterable, List, Optional, Any, Tuple, Union

import numpy as np

from speasy.core.data_containers import (
    DataContainer,
    VariableAxis,
    VariableTimeAxis,
    _to_index,
    fill_value_mask,
    np_build_result_name
)
from speasy.core import html_repr
from speasy.plotting import Plot
from .base_product import SpeasyProduct

if TYPE_CHECKING:
    import astropy.table
    import pandas as pds
    import xarray


def _values(input: Any) -> Any:
    if isinstance(input, SpeasyVariable):
        return input.values
    if isinstance(input, (list, tuple)):
        return type(input)(map(_values, input))
    return input


_JOINING_FUNCTIONS = {'concatenate', 'stack', 'vstack', 'hstack', 'dstack', 'column_stack', 'row_stack', 'append',
                      'block'}


def _refuse_joining(func):
    if func.__name__ in _JOINING_FUNCTIONS:
        raise TypeError(
            f"numpy.{func.__name__} can't join SpeasyVariables: use speasy.products.variable.merge() to join them "
            f"in time, or pass their .values to get a plain numpy array.")


def _check_time_axis(axis: VariableTimeAxis, values: DataContainer):
    if not isinstance(axis, VariableTimeAxis):
        raise TypeError(
            f"axes[0] must be a VariableTimeAxis instance, got {type(axis)}"
        )
    if axis.shape[0] != values.shape[0]:
        raise ValueError(
            f"Time and data must have the same length, got time:{len(axis)} and data:{len(values)}"
        )


def _check_time_dependent_axis(axis: VariableAxis, axis_index, time_axis: VariableTimeAxis, values: DataContainer):
    if axis.shape[0] != len(time_axis):
        raise ValueError(
            f"Time dependent axis must have the same length than time axis, got {len(axis)} and {len(time_axis)}"
        )
    if (axis.shape != values.shape) and (axis.shape[1] != values.shape[axis_index]):
        raise ValueError(
            f"Axis {axis_index} must match data shape, got axis:{axis.shape} and values:{values.shape}"
        )


def _check_time_independent_axis(axis: VariableAxis, axis_index, values: DataContainer):
    # an axis spanning every non-time dimension gives a coordinate per data cell instead of one
    # value per index, the way CDAWeb ships map products (GOLD's latitude/longitude grids). Same
    # allowance as the time dependent case above, where the grid also varies with time.
    if (axis.shape != values.shape[1:]) and (axis.shape[0] != values.shape[axis_index]):
        raise ValueError(
            f"Axis {axis_index} must match data shape, got axis:{axis.shape} and values:{values.shape}"
        )


def _check_extra_axes(time_axis: VariableTimeAxis, axes: List[VariableAxis], values: DataContainer):
    for index, axis in enumerate(axes):
        if not isinstance(axis, VariableAxis):
            raise TypeError(
                f"axes[1:] must be a VariableAxis instance, got {type(axis)}"
            )
        if axis.is_time_dependent:
            _check_time_dependent_axis(axis, index + 1, time_axis, values)
        else:
            _check_time_independent_axis(axis, index + 1, values)


def _check_axes(axes: List[VariableAxis or VariableTimeAxis], values: DataContainer):
    if len(axes) == 0:
        raise ValueError("At least one axis (time axis) must be provided")
    _check_time_axis(axes[0], values)
    _check_extra_axes(axes[0], axes[1:], values)


@dataclass(frozen=True, eq=False)
class _DataFrameOrigin:
    # eq=False: pandas compares attrs when concatenating frames, and a meta dict holding numpy arrays
    # can't be compared with ==, so frames from different variables simply drop it.
    name: str = "Unknown"
    meta: Dict = field(default_factory=dict)
    time_name: str = "time"
    time_meta: Dict = field(default_factory=dict)


def _dataframe_origin(df: "pds.DataFrame") -> _DataFrameOrigin:
    origin = df.attrs.get("speasy")
    return origin if isinstance(origin, _DataFrameOrigin) else _DataFrameOrigin()


def _as_time_shift(value) -> Optional[np.timedelta64]:
    if isinstance(value, np.timedelta64):
        return value
    if isinstance(value, timedelta):
        return np.timedelta64(value)
    return None


class SpeasyVariable(SpeasyProduct):
    """SpeasyVariable object. Base class for storing variable data.

    Attributes
    ----------
    time: numpy.ndarray
        time vector (x-axis data)
    values: numpy.ndarray
        data
    meta: Optional[dict]
        metadata
    columns: Optional[List[str]]
        column names, might be empty for spectrograms or 3D+ data
    axes: List[np.ndarray]
        Collection composed of time axis plus eventual additional axes according to values' shape
    axes_labels: List[str]
        Axes names
    unit: str
        Values physical unit
    name: str
        SpeasyVariable name
    nbytes: int
        memory usage in bytes
    fill_value: Any
        fill value if found in meta-data
    valid_range: Tuple[Any, Any]
        valid range if found in meta-data

    Methods
    -------
    view:
        Returns a view of the current variable within the desired :data:`index_range`
    to_dataframe:
        Converts the variable to a pandas.DataFrame object
    from_dataframe:
        Builds a SpeasyVariable from a pandas.DataFrame object
    to_astropy_table:
        Converts the variable to an astropy.table.Table
    unit_applied:
        Returns a copy where values are astropy.units.Quantity
    filter_columns:
        Returns a copy only containing selected columns
    replace_fillval_by_nan:
        Returns a SpeasyVaraible with NaN instead of fill value if fill value is set in meta data
    plot:
        Plot the data with matplotlib by default
    to_dictionary:
        Converts a SpeasyVariable to a Python dictionary, mostly used for serialization purposes
    copy:
        Returns a copy

    """

    __slots__ = ["__values_container", "__columns", "__axes"]
    __LIKE_NP_FUNCTIONS__ = {'zeros_like', 'empty_like', 'ones_like'}

    def __init__(
        self,
        axes: List[VariableAxis or VariableTimeAxis],
        values: DataContainer,
        columns: Optional[List[str]] = None,
    ):
        super().__init__()
        _check_axes(axes, values)

        if not isinstance(values, DataContainer):
            raise TypeError(
                f"values must be a DataContainer instance, got {type(values)}"
            )

        self.__columns = list(map(str.strip, columns or []))
        if values.ndim == 1:
            # to be consistent with pandas
            values = values.reshape((-1, 1))

        self.__values_container = values
        self.__axes = axes

    def view(self, index_range: Union[slice, np.ndarray]) -> "SpeasyVariable":
        """Return view of the current variable within the desired :data:`index_range`.

        Parameters
        ----------
        index_range: slice
            index range

        Returns
        -------
        speasy.common.variable.SpeasyVariable
            view of the variable on the given range
        """
        if (type(index_range) is np.ndarray) and (index_range.dtype == bool):
            index_range = np.all(index_range, axis=tuple(range(1, index_range.ndim)), keepdims=False)
        return SpeasyVariable(
            axes=[
                axis[index_range] if axis.is_time_dependent else axis
                for axis in self.__axes
            ],
            values=self.__values_container[index_range],
            columns=self.columns,
        )

    def copy(self, name=None) -> "SpeasyVariable":
        """Makes a deep copy the variable

        Parameters
        ----------
        name: str, optional
            new variable name, by default None, keeps the same name

        Returns
        -------
        SpeasyVariable
            deep copy the variable
        """
        return SpeasyVariable(
            axes=deepcopy(self.__axes),
            values=self.__values_container.copy(name=name),
            columns=deepcopy(self.columns),
        )

    def with_labels(self, labels: List[str]) -> "SpeasyVariable":
        """Builds a SpeasyVariable with new column names, sharing this variable's axes and values

        Parameters
        ----------
        labels : List[str]
            new column names

        Returns
        -------
        SpeasyVariable
            a SpeasyVariable with the given column names, without copying the data
        """
        return SpeasyVariable(axes=list(self.__axes), values=self.__shared_values(meta={}), columns=labels)

    def with_meta(self, meta: Dict) -> "SpeasyVariable":
        """Builds a SpeasyVariable whose meta-data is this variable's, updated with meta, sharing axes and values

        Parameters
        ----------
        meta : Dict
            meta-data entries to add or replace

        Returns
        -------
        SpeasyVariable
            a SpeasyVariable with the merged meta-data, without copying the data
        """
        return SpeasyVariable(axes=list(self.__axes), values=self.__shared_values(meta), columns=self.columns)

    def __shared_values(self, meta: Dict) -> DataContainer:
        # A new container over the same array: the data is shared, the meta-data dict is not.
        return DataContainer(
            values=self.__values_container.values,
            meta={**self.__values_container.meta, **meta},
            name=self.__values_container.name,
            is_time_dependent=self.__values_container.is_time_dependent,
        )

    def filter_columns(self, columns: List[str]) -> "SpeasyVariable":
        """Builds a SpeasyVariable with only selected columns

        Parameters
        ----------
        columns : List[str]
            list of column names to keep

        Returns
        -------
        SpeasyVariable
            a SpeasyVariable with only selected columns
        """
        labels = self.__labels()
        unknown = [c for c in columns if c not in labels]
        if unknown:
            raise KeyError(f"Unknown column(s) {unknown}, this variable has {labels}")
        indexes = [labels.index(c) for c in columns]
        if len(self.__axes) == 1:
            axes = deepcopy(self.__axes)
        elif len(self.__axes) == 2:
            column_axis = self.__axes[1]
            axes = [deepcopy(self.__axes[0]),
                    column_axis.select((slice(None), indexes) if column_axis.is_time_dependent else indexes)]
        else:
            raise ValueError("filter_columns is only supported for table-like variables with 1 or 2 axes")

        return SpeasyVariable(
            axes=axes,
            values=DataContainer(
                is_time_dependent=self.__values_container.is_time_dependent,
                name=self.__values_container.name,
                meta=deepcopy(self.__values_container.meta),
                values=self.__values_container.values[:, indexes],
            ),
            columns=columns,
        )

    def __eq__(self, other: Union["SpeasyVariable", float, int]) -> bool:
        """Check if this variable equals another. Or apply the numpy array comparison if other is a scalar.

        Parameters
        ----------
        other: speasy.common.variable.SpeasyVariable, float, int
            SpeasyVariable or scalar to compare with

        Returns
        -------
        bool, np.ndarray
            True if both variables are equal or an array with the element wise comparison between values and the given scalar
        """
        if type(other) is SpeasyVariable:
            return self.__axes == other.__axes and self.__values_container == other.__values_container
        else:
            return self.values.__eq__(other)

    def __ne__(self, other: Union["SpeasyVariable", float, int]) -> bool:
        if type(other) is SpeasyVariable:
            return not (other == self)
        else:
            return self.values.__ne__(other)

    def __len__(self):
        return len(self.__axes[0])

    def __getitem__(self, key):
        if isinstance(key, slice):
            return self.view(
                slice(_to_index(key.start, self.time),
                      _to_index(key.stop, self.time))
            )
        if self.__indexes_dimensions(key):
            return self.__along_dimensions(key)
        if type(key) is tuple and len(key) == 2 and not isinstance(key[0], (str, np.ndarray)):
            return self[key[0]][self.__column_names(key[1])]
        if type(key) in (list, tuple):
            if type(key[0]) is np.ndarray:
                return self.view(key[0])
            elif all(map(lambda v: type(v) is str, key)):
                return self.filter_columns(key)
        if type(key) is str:
            return self.filter_columns([key])
        if type(key) is np.ndarray:
            return self.view(key)
        if isinstance(key, (int, np.integer)) and not isinstance(key, bool):
            return self.view(self.__row_slice(key))
        raise ValueError(
            f"No idea how to slice SpeasyVariable with given value: {key!r}. Use an int or a slice for rows "
            f"(by position or by time), a column name or a list of them, a boolean mask or an array of row indexes, "
            f"or rows then columns as in var[rows, columns].")

    def __indexes_dimensions(self, key) -> bool:
        """Ints, slices and row masks index dimensions; a column name, or a list of them, keeps picking columns."""
        if type(key) is not tuple or any(isinstance(k, str) for k in key):
            return False
        return len(key) > 2 or (len(key) == 2 and self.ndim > 2 and isinstance(key[1], (int, np.integer, slice)))

    def __along_dimensions(self, key: tuple) -> "SpeasyVariable":
        """var[rows, k1, k2, ...]: rows as usual, then an int (drops the axis) or a slice per dimension, like numpy."""
        if len(key) > self.ndim:
            raise IndexError(f"{len(key)} indices for a variable with {self.ndim} dimensions")
        var = self if isinstance(key[0], slice) and key[0] == slice(None) else self[key[0]]
        for dimension in reversed(range(1, len(key))):
            var = var.__take(dimension, key[dimension])
        return var

    def __take(self, dimension: int, index) -> "SpeasyVariable":
        if isinstance(index, bool) or not isinstance(index, (int, np.integer, slice)):
            raise ValueError(f"dimension {dimension} takes an int or a slice, got {index!r}")
        if isinstance(index, slice) and index == slice(None):
            return self
        values = self.values[(slice(None),) * dimension + (index,)]
        axes = [self.__axis_taken(ax, i, dimension, index) for i, ax in enumerate(self.__axes)
                if not (i == dimension and not isinstance(index, slice))]
        return SpeasyVariable(
            axes=axes,
            values=DataContainer(values=values, name=self.__values_container.name,
                                 meta=deepcopy(self.__values_container.meta),
                                 is_time_dependent=self.__values_container.is_time_dependent),
            columns=self.__columns_taken(dimension, index, values))

    def __axis_taken(self, ax, position: int, dimension: int, index):
        """An axis sliced on its own dimension: a grid axis spans the data's dimensions, a record-varying one keeps
        time first, any other one is only cut when it is the axis of that dimension."""
        if position != 0 and ax.shape == self.values.shape:
            return ax.select((slice(None),) * dimension + (index,))
        if position != 0 and ax.shape == self.values.shape[1:]:
            return ax.select((slice(None),) * (dimension - 1) + (index,))
        if position != dimension:
            return deepcopy(ax)
        return ax.select((slice(None), index) if ax.is_time_dependent else index)

    def __columns_taken(self, dimension: int, index, values: np.ndarray) -> List[str]:
        if dimension != 1:
            return list(self.__columns)
        if isinstance(index, slice) and len(self.__columns) == self.values.shape[1]:
            return list(self.__columns[index])
        return [f"column_{i}" for i in range(values.shape[1] if values.ndim > 1 else 1)]

    def __labels(self) -> List[str]:
        """The column names; a variable without any, as sel and integrate return, gets numpy's column_i ones."""
        if self.__columns or self.values.ndim < 2:
            return self.__columns
        return [f"column_{i}" for i in range(self.values.shape[1])]

    def __column_names(self, selection) -> List[str]:
        labels = self.__labels()
        if isinstance(selection, slice):
            return labels[selection]
        selection = [selection] if isinstance(selection, (str, int, np.integer)) else selection
        if any(not isinstance(c, str) and not -len(labels) <= c < len(labels) for c in selection):
            raise IndexError(f"Column {selection} is out of range for a SpeasyVariable with {len(labels)} columns")
        return [c if isinstance(c, str) else labels[c] for c in selection]

    def __row_slice(self, index: int) -> slice:
        if not -len(self) <= index < len(self):
            raise IndexError(f"Row {index} is out of range for a SpeasyVariable with {len(self)} rows")
        return slice(index, index + 1 or None)

    def __setitem__(self, k, v: Union["SpeasyVariable", float, int]):
        if type(v) is SpeasyVariable:
            self.__values_container[k] = v.__values_container
            for axis, src_axis in zip(self.__axes, v.__axes):
                if axis.is_time_dependent:
                    axis[k] = src_axis
        else:
            self.__values_container[k] = v

    def __ge__(self, other):
        return np.greater_equal(self, other)

    def __gt__(self, other):
        return np.greater(self, other)

    def __le__(self, other):
        return np.less_equal(self, other)

    def __lt__(self, other):
        return np.less(self, other)

    def __mul__(self, other):
        return np.multiply(self, other)

    def __rmul__(self, other):
        return self.__mul__(other)

    def __pow__(self, power, modulo=None):
        return np.power(self, power)

    def __add__(self, other):
        if (shift := _as_time_shift(other)) is not None:
            result = self.copy(name=f"shifted({self.name}, {shift})")
            result.time[:] += shift
            return result
        return np.add(self, other)

    def __radd__(self, other):
        return np.add(other, self)

    def __sub__(self, other):
        if (shift := _as_time_shift(other)) is not None:
            result = self.copy(name=f"shifted({self.name}, -{shift})")
            result.time[:] -= shift
            return result
        return np.subtract(self, other)

    def __rsub__(self, other):
        return np.subtract(other, self)

    def __truediv__(self, other):
        return np.divide(self, other)

    def __floordiv__(self, other):
        return np.floor_divide(self, other)

    def __rfloordiv__(self, other):
        return np.floor_divide(other, self)

    def __mod__(self, other):
        return np.mod(self, other)

    def __rmod__(self, other):
        return np.mod(other, self)

    def __divmod__(self, other):
        return self // other, self % other

    def __rdivmod__(self, other):
        return other // self, other % self

    def __rtruediv__(self, other):
        return np.divide(other, self)

    def __neg__(self):
        return np.negative(self)

    def __pos__(self):
        return np.positive(self)

    def __abs__(self):
        return np.absolute(self)

    def __reduced_dimensions(self, axis) -> tuple:
        """numpy's ``axis`` argument as sorted non-negative dimensions; () when nothing is reduced."""
        if axis is None:
            return ()
        return tuple(sorted({a % self.ndim for a in (axis if isinstance(axis, tuple) else (axis,))}))

    def __np_build_axes__(self, other, axis=None, func=None):
        dimensions = self.__reduced_dimensions(axis)
        if not dimensions or self.ndim == other.ndim:
            return deepcopy(self.__axes)
        return [deepcopy(self.__reduce_axis(i, ax, dimensions))
                for i, ax in enumerate(self.__axes) if i not in dimensions]

    def __np_columns(self, result, axis) -> List[str]:
        """The column names belong to dimension 1: they stay when it does."""
        if 1 not in self.__reduced_dimensions(axis) and result.shape[1:2] == (len(self.__columns),):
            return list(self.__columns)
        return [f"column_{i}" for i in range(result.shape[1] if result.ndim > 1 else 1)]

    @staticmethod
    def __refuse_keepdims(kwargs):
        if kwargs.get('keepdims'):
            raise ValueError("keepdims=True is not supported on a SpeasyVariable: a kept dimension has no axis "
                             "values. Reduce without it, or use np.sum(var.values, ..., keepdims=True) for a plain "
                             "array.")

    def __reduce_axis(self, index: int, ax, reduced_dimensions: tuple):
        """Drops the reduced dimension from an axis that carries a coordinate per data cell.

        Such an axis spans the data's dimensions, so losing one of them means losing the same
        dimension of the axis -- offset by one when the axis does not carry the time dimension.
        Axes holding one value per index are unaffected, they never described that dimension.
        """
        if index == 0:
            return ax
        if ax.shape == self.values.shape:
            return np.mean(ax, axis=reduced_dimensions, keepdims=False)
        if ax.shape == self.values.shape[1:]:
            return np.mean(ax, axis=tuple(d - 1 for d in reduced_dimensions), keepdims=False)
        return ax

    def __array_function__(self, func, types, args, kwargs):
        if func.__name__ in SpeasyVariable.__LIKE_NP_FUNCTIONS__:
            return SpeasyVariable.__dict__[func.__name__].__func__(self)
        if 'out' in kwargs:
            raise ValueError("out parameter is not supported")
        self.__refuse_keepdims(kwargs)
        _refuse_joining(func)
        f_args = [_values(arg) for arg in args]
        f_kwargs = {name: _values(value) for name, value in kwargs.items()}
        res = func(*f_args, **f_kwargs)
        if np.isscalar(res):
            return res
        axis = kwargs.get('axis', None)
        if isinstance(res, np.ndarray):
            if res.shape != self.shape and (res.shape[0] != len(self.time) or 0 in self.__reduced_dimensions(axis)):
                return res
        return SpeasyVariable(
            axes=self.__np_build_axes__(res, axis=axis),
            values=DataContainer(values=res,
                                 name=np_build_result_name(func, *args, **kwargs),
                                 meta=deepcopy(self.__values_container.meta)),
            columns=self.__np_columns(res, axis),
        )

    def __array__(self, dtype=None, copy=None):
        return np.array(self.values, dtype=dtype, copy=copy)

    def __array_ufunc__(self, ufunc, method, *inputs, out: 'SpeasyVariable' or None = None, **kwargs):
        if out is not None:
            _out = _values(out[0])
        else:
            _out = None
        values = ufunc(*list(map(_values, inputs)), **{name: _values(value) for name, value in kwargs.items()}, out=_out)

        axes = self.__np_build_axes__(values, axis=kwargs.get('axis', None))

        if out is not None:
            return out[0] if len(out) == 1 else out
        if type(values) is np.ndarray and values.dtype == bool:
            return np.all(values, axis=tuple(range(1, values.ndim)), keepdims=True)
        else:
            return SpeasyVariable(
                axes=axes,
                values=DataContainer(values=values,
                                     name=np_build_result_name(ufunc, *inputs, **kwargs),
                                     meta=deepcopy(self.__values_container.meta)),
                columns=[f"column_{i}" for i in range(values.shape[1])],
            )

    @property
    def ndim(self):
        return self.__values_container.ndim

    @property
    def shape(self):
        return self.__values_container.shape

    @property
    def dtype(self):
        return self.__values_container.dtype

    def astype(self, dtype) -> "SpeasyVariable":
        """Returns a SpeasyVariable with values converted to given dtype

        Parameters
        ----------
        dtype : str or np.dtype or type
            desired dtype

        Returns
        -------
        SpeasyVariable
            SpeasyVariable with values converted to given dtype
        """
        return SpeasyVariable(
            axes=deepcopy(self.__axes),
            values=self.__values_container.astype(dtype),
            columns=deepcopy(self.__columns),
        )

    @property
    def name(self) -> str:
        """SpeasyVariable name

        Returns
        -------
        str
            SpeasyVariable name
        """
        return self.__values_container.name

    @property
    def values(self) -> np.array:
        """SpeasyVariable values

        Returns
        -------
        np.array
            SpeasyVariable values
        """
        return self.__values_container.values

    @property
    def time(self) -> np.array:
        """Time axis values, equivalent to var.axes[0].values

        Returns
        -------
        np.array
            time axis values as numpy array of datetime64[ns]
        """
        return self.__axes[0].values

    @property
    def meta(self) -> Dict:
        """SpeasyVariable meta-data

        Returns
        -------
        Dict
            SpeasyVariable meta-data
        """
        return self.__values_container.meta

    @property
    def axes(self) -> List[VariableTimeAxis or VariableAxis]:
        """SpeasyVariable axes, axis 0 is always a VariableTimeAxis, there should be the same number of axes than values dimensions

        Returns
        -------
        List[VariableTimeAxis or VariableAxis]
            list of variable axes
        """
        return self.__axes

    @property
    def axes_labels(self) -> List[str]:
        """Axes names respecting axes order

        Returns
        -------
        List[str]
            list of axes names
        """
        return [axis.name for axis in self.__axes]

    @property
    def columns(self) -> List[str]:
        """SpeasyVariable columns names when it makes sense

        Returns
        -------
        List[str]
            list of columns names
        """
        return self.__columns

    @property
    def unit(self) -> str:
        """SpeasyVariable unit if found in meta-data

        Returns
        -------
        str
            unit if found in meta-data
        """
        return self.__values_container.unit

    @property
    def nbytes(self) -> int:
        """SpeasyVariable's values and axes memory usage

        Returns
        -------
        int
            number of bytes used to store values and axes
        """
        return self.__values_container.nbytes + np.sum(
            list(map(lambda ax: ax.nbytes, self.__axes))
        )

    @property
    def fill_value(self) -> Optional[Any]:
        """SpeasyVariable fill value if found in meta-data

        Returns
        -------
        Any
            fill value if found in meta-data
        """
        return self.meta.get("FILLVAL", None)

    @property
    def valid_range(self) -> Optional[Tuple[Any, Any]]:
        """SpeasyVariable valid range if found in meta-data

        Returns
        -------
        Tuple[Any, Any]
            valid range if found in meta-data
        """
        return self.meta.get("VALIDMIN", None), self.meta.get("VALIDMAX", None)

    def unit_applied(self, unit: str or None = None, copy=True) -> "SpeasyVariable":
        """Returns a SpeasyVariable with given or automatically found unit applied to values

        Parameters
        ----------
        unit : str or None, optional
            Use given unit or gets one from variable metadata, by default None
        copy : bool, optional
            Preserves source variable and returns a modified copy if true, by default True

        Returns
        -------
        SpeasyVariable
            SpeasyVariable identic to source one with values converted to astropy.units.Quantity according to given or found unit

        Notes
        -----
        This interface assume that there is only one unit for the whole variable since all stored in the same array

        See Also
        --------
        unit: returns variable unit if found in meta-data
        """
        if copy:
            axes = deepcopy(self.__axes)
            values = deepcopy(self.__values_container)
            columns = deepcopy(self.__columns)
        else:
            axes = self.__axes
            values = self.__values_container
            columns = self.__columns
        return SpeasyVariable(
            axes=axes, values=values.unit_applied(unit), columns=columns
        )

    def to_astropy_table(self) -> "astropy.table.Table":
        """Convert the variable to an astropy.Table object.

        Parameters
        ----------
        datetime_index: bool
            boolean indicating that the index is datetime

        Returns
        -------
        astropy.Table:
            Variable converted to astropy.Table

        See Also
        --------
        from_dataframe: builds a SpeasyVariable from a pandas DataFrame
        to_dataframe: exports a SpeasyVariable to a pandas DataFrame
        """
        import astropy.table
        import astropy.units
        try:
            units = astropy.units.Unit(self.meta["UNITS"])
        except (ValueError, KeyError):
            units = None
        df = self.to_dataframe()
        umap = {c: units for c in df.columns}
        return astropy.table.Table.from_pandas(df, units=umap, index=True)

    def to_dataframe(self) -> "pds.DataFrame":
        """Convert the variable to a pandas.DataFrame object.

        Returns
        -------
        pandas.DataFrame:
            Variable converted to Pandas DataFrame

        See Also
        --------
        from_dataframe: builds a SpeasyVariable from a pandas DataFrame
        to_astropy_table: exports a SpeasyVariable to an astropy.Table object
        """
        import pandas as pds
        self.__check_table_like()
        df = pds.DataFrame(
            index=self.time, data=self.values, columns=self.__columns, copy=True
        )
        df.attrs["speasy"] = _DataFrameOrigin(name=self.name, meta=deepcopy(self.meta),
                                              time_name=self.__axes[0].name, time_meta=deepcopy(self.__axes[0].meta))
        return df

    def __check_table_like(self):
        shape = self.__values_container.shape
        if len(shape) != 2:
            raise ValueError(
                f"Can't convert SpeasyVariable {self.name} with shape {shape} to a DataFrame, only 1D/2D variables "
                f"are accepted. Reduce the extra dimensions first, for instance with numpy.sum(variable, axis=2).")
        if len(self.__columns) != shape[1]:
            raise ValueError(
                f"Can't convert SpeasyVariable {self.name} to a DataFrame: it has {len(self.__columns)} column names "
                f"for {shape[1]} columns. Name them first with variable.with_labels([...]).")

    @staticmethod
    def from_dataframe(df: "pds.DataFrame", meta: Optional[Dict[str, Any]] = None,
                       name: Optional[str] = None) -> "SpeasyVariable":
        """Load from pandas.DataFrame object.

        Parameters
        ----------
        df: pandas.DataFrame
            Input DataFrame to convert
        meta: Optional[Dict[str, Any]], optional
            Optional metadata dictionary, by default the one saved by :meth:`to_dataframe` in df.attrs, else empty
        name: str, optional
            Variable name, by default the one saved by :meth:`to_dataframe` in df.attrs, else "Unknown"

        Returns
        -------
        SpeasyVariable:
            Variable created from DataFrame

        See Also
        --------
        to_dataframe: exports a SpeasyVariable to a pandas DataFrame
        to_astropy_table: exports a SpeasyVariable to an astropy.Table object
        """
        import pandas as pds
        if isinstance(df.index, pds.DatetimeIndex):
            index = df.index if df.index.tz is None else df.index.tz_convert(None)
            time = index.values.astype("datetime64[ns]")
        elif len(df.index) and hasattr(df.index[0], "timestamp"):
            time = np.array(
                [np.datetime64(round(d.timestamp() * 1e9), "ns") for d in df.index]
            )
        else:
            raise ValueError(
                "Can't convert DataFrame index to datetime64[ns] array: index the DataFrame by time first, "
                "for instance with df.set_index(pandas.to_datetime(df['time'])).")
        origin = _dataframe_origin(df)
        return SpeasyVariable(
            axes=[VariableTimeAxis(values=time, meta=deepcopy(origin.time_meta), name=origin.time_name)],
            values=DataContainer(values=df.values, meta=deepcopy(origin.meta) if meta is None else meta,
                                 name=name or origin.name),
            columns=list(df.columns),
        )

    def to_dataarray(self) -> "xarray.DataArray":
        """Convert the variable to an xarray.DataArray, needs the optional xarray package.

        Dimensions and coordinates are named after the axes, ISTP metadata (UNITS, FILLVAL, VALIDMIN/MAX)
        becomes the CF attributes (units, _FillValue, valid_min/max). Values are left untouched, fill
        values included. A single column variable becomes a 1D DataArray.

        Returns
        -------
        xarray.DataArray

        See Also
        --------
        from_dataarray: builds a SpeasyVariable from an xarray.DataArray
        """
        from .xarray_conversion import to_dataarray
        return to_dataarray(self)

    @staticmethod
    def from_dataarray(da: "xarray.DataArray", time_dim: Optional[str] = None) -> "SpeasyVariable":
        """Build a SpeasyVariable from an xarray.DataArray.

        Parameters
        ----------
        da: xarray.DataArray
            Input DataArray, its dimensions can be in any order
        time_dim: str, optional
            Name of the time dimension, by default the only dimension indexed by datetimes
            (or the one named time/epoch when there are several)

        Returns
        -------
        SpeasyVariable
            Time first, then one axis per dimension from its coordinate. Naive times are taken as UTC.

        See Also
        --------
        to_dataarray: exports a SpeasyVariable to an xarray.DataArray
        speasy.products.Dataset.from_xarray: converts a whole xarray.Dataset
        """
        from .xarray_conversion import variable_parts
        axes, values, columns = variable_parts(da, time_dim=time_dim)
        return SpeasyVariable(axes=axes, values=values, columns=columns)

    def to_dictionary(self, array_to_list=False) -> Dict[str, object]:
        """Converts SpeasyVariable to dictionary

        Parameters
        ----------
        array_to_list : bool, optional
            Converts numpy arrays to Python Lists when true, by default False

        Returns
        -------
        Dict[str, object]

        See Also
        --------
        from_dictionary: builds variable from dictionary
        """
        return {
            "axes": [
                axis.to_dictionary(array_to_list=array_to_list) for axis in self.__axes
            ],
            "values": self.__values_container.to_dictionary(
                array_to_list=array_to_list
            ),
            "columns": deepcopy(self.__columns),
        }

    @staticmethod
    def from_dictionary(dictionary: Dict[str, object] or None) -> "SpeasyVariable" or None:
        """Builds a SpeasyVariable from a well formed dictionary

        Returns
        -------
        SpeasyVariable or None

        See Also
        --------
        to_dictionary: exports SpeasyVariable to dictionary
        """
        if dictionary is not None:
            axes = dictionary["axes"]
            axes = [VariableTimeAxis.from_dictionary(axes[0])] + [
                VariableAxis.from_dictionary(axis) for axis in axes[1:]
            ]

            return SpeasyVariable(
                values=DataContainer.from_dictionary(dictionary["values"]),
                axes=axes,
                columns=dictionary.get("columns", None),
            )
        else:
            return None

    @property
    def plot(self, *args, **kwargs):
        """Plot the variable, tries to do its best to detect variable type and to populate plot labels

        """
        return Plot(
            values=self.__values_container, columns_names=self.columns, axes=self.axes
        )

    def replace_fillval_by_nan(self, inplace=False, convert_to_float=False) -> "SpeasyVariable":
        """Replaces fill values by NaN, non float values are automatically converted to float if convert_to_float is True.
        Fill value is taken from metadata field "FILLVAL"

        Parameters
        ----------
        inplace : bool, optional
            Modifies source variable when true else modifies and returns a copy, by default False
        convert_to_float : bool, optional
            Automatically converts variable to float if true and needed, by default False.

        Returns
        -------
        SpeasyVariable
            source variable or copy with fill values replaced by NaN

        See Also
        --------
        clamp_with_nan: replaces values outside valid range by NaN
        sanitized: removes fill and invalid values
        """
        # @TODO replace by a match case when Python 3.9 is EOL
        need_convert = convert_to_float and not np.issubdtype(self.dtype, np.floating)
        if inplace:
            res = self
            if need_convert:
                res.__values_container = res.__values_container.astype(float)
        elif not need_convert:
            res = deepcopy(self)  # no need to convert, just copy because not inplace
        else:
            res = self.astype(float)  # need to convert, do it on a new variable
        if (mask := fill_value_mask(res.values, res.meta)) is not None:
            res.__put_nan(mask, "replace_fillval_by_nan")
        return res

    def __put_nan(self, mask: np.ndarray, method: str):
        if not np.any(mask):
            return
        if not np.issubdtype(self.dtype, np.inexact):
            raise ValueError(f"{self.name} holds {self.dtype} values, which can't hold NaN: "
                             f"call {method}(convert_to_float=True)")
        self.values[mask] = np.nan

    def clamp_with_nan(self, inplace=False, valid_min=None, valid_max=None, convert_to_float=False) -> "SpeasyVariable":
        """Replaces values outside valid range by NaN, valid range is taken from metadata fields "VALIDMIN" and "VALIDMAX".
        Automatically converts variable to float if convert_to_float is True and needed.

        Parameters
        ----------
        inplace : bool, optional
            Modifies source variable when true else modifies and returns a copy, by default False
        valid_min : Float, optional
            Optional minimum valid value, takes metadata field "VALIDMIN" if not provided, by default None
        valid_max : Float, optional
            Optional maximum valid value, takes metadata field "VALIDMAX" if not provided, by default None
        convert_to_float : bool, optional
            Automatically converts variable to float if true and needed, by default False.

        Returns
        -------
        SpeasyVariable
            source variable or copy with values clamped by NaN

        See Also
        --------
        replace_fillval_by_nan: replaces fill values by NaN
        sanitized: removes fill and invalid values
        """
        # @TODO replace by a match case when Python 3.9 is EOL
        if inplace:
            res = self
            if convert_to_float and not np.issubdtype(self.dtype, np.floating):
                res.__values_container = res.__values_container.astype(float)
        else:
            if convert_to_float and not np.issubdtype(self.dtype, np.floating):
                res = self.astype(float)
            else:
                res = deepcopy(self)
        res.__put_nan(self._out_of_range_mask(valid_min, valid_max), "clamp_with_nan")
        return res

    def _out_of_range_mask(self, valid_min=None, valid_max=None) -> np.ndarray:
        # Compares raw values because comparisons on a SpeasyVariable reduce to one bool per row.
        valid_min = self.valid_range[0] if valid_min is None else valid_min
        valid_max = self.valid_range[1] if valid_max is None else valid_max
        mask = np.zeros(self.values.shape, dtype=bool)
        if valid_min is not None:
            mask |= self.values < np.asarray(valid_min)
        if valid_max is not None:
            mask |= self.values > np.asarray(valid_max)
        return mask

    def sanitized(self, drop_fill_values=True, drop_out_of_range_values=True, drop_nan_and_inf=True, valid_min=None,
                  valid_max=None) -> "SpeasyVariable":
        """Returns a copy of the variable with fill values and invalid values removed

        Parameters
        ----------
        drop_fill_values : bool, optional
            Remove fill values, by default True
        drop_out_of_range_values : bool, optional
            Remove values outside valid range, by default True
        drop_nan_and_inf : bool, optional
            Remove NaN and Infinite values, by default True
        valid_min : Float, optional
            Minimum valid value, takes metadata field "VALIDMIN" if not provided, by default None
        valid_max : Float, optional
            Maximum valid value, takes metadata field "VALIDMAX" if not provided, by default None

        Returns
        -------
        SpeasyVariable
            source variable or copy with fill and invalid values removed

        See Also
        --------
        replace_fillval_by_nan: replaces fill values by NaN
        clamp_with_nan: replaces values outside valid range by NaN
        """
        indexes = []
        if drop_nan_and_inf:
            indexes.append(np.isfinite(self).reshape(-1))
        if drop_fill_values and self.fill_value is not None:
            indexes.append(np.all(self != self.fill_value, axis=tuple(range(1, self.ndim))))
        if drop_out_of_range_values:
            out_of_range = self._out_of_range_mask(valid_min, valid_max)
            indexes.append(~np.any(out_of_range, axis=tuple(range(1, out_of_range.ndim))))
        if len(indexes) == 0:
            raise ValueError(
                "No filtering applied, please set at least one of drop_fill_values, drop_out_of_range_values or drop_nan_and_inf to True")
        return self[
            np.logical_and.reduce(indexes)
        ]

    @staticmethod
    def reserve_like(other: "SpeasyVariable", length: int = 0) -> "SpeasyVariable":
        """Create a SpeasyVariable of given length and with the same properties than given variable but unset values

        Parameters
        ----------
        other : SpeasyVariable
            variable used as reference for shape and meta-data
        length : int, optional
            output variable length, by default 0

        Returns
        -------
        SpeasyVariable
            a SpeasyVariable similar to given one of given length
        """
        axes = []
        for axis in other.__axes:
            if axis.is_time_dependent:
                new_axis = type(axis).reserve_like(axis, length)
                axes.append(new_axis)
            else:
                axes.append(deepcopy(axis))
        return SpeasyVariable(
            values=DataContainer.reserve_like(
                other.__values_container, length),
            axes=axes,
            columns=other.columns,
        )

    @staticmethod
    def empty_like(other: "SpeasyVariable") -> "SpeasyVariable":
        """Create a SpeasyVariable with the same properties than given variable but unset values

        Parameters
        ----------
        other : SpeasyVariable
            variable used as reference for shape and meta-data

        Returns
        -------
        SpeasyVariable
            a SpeasyVariable similar to given one
        """
        return SpeasyVariable(
            values=DataContainer.empty_like(other.__values_container),
            axes=deepcopy(other.__axes),
            columns=deepcopy(other.columns),
        )

    @staticmethod
    def zeros_like(other: "SpeasyVariable") -> "SpeasyVariable":
        """Create a SpeasyVariable with the same properties than given variable but filled with zeros

        Parameters
        ----------
        other : SpeasyVariable
            variable used as reference for shape and meta-data

        Returns
        -------
        SpeasyVariable
            a SpeasyVariable similar to given one filled with zeros
        """
        return SpeasyVariable(
            values=DataContainer.zeros_like(other.__values_container),
            axes=deepcopy(other.__axes),
            columns=deepcopy(other.columns),
        )

    @staticmethod
    def ones_like(other: "SpeasyVariable") -> "SpeasyVariable":
        """Create a SpeasyVariable with the same properties than given variable but filled with ones

        Parameters
        ----------
        other : SpeasyVariable
            variable used as reference for shape and meta-data

        Returns
        -------
        SpeasyVariable
            a SpeasyVariable similar to given one filled with ones
        """
        return SpeasyVariable(
            values=DataContainer.ones_like(other.__values_container),
            axes=deepcopy(other.__axes),
            columns=deepcopy(other.columns),
        )

    def __fields(self) -> List[Tuple[str, Any]]:
        import humanize
        time_range = [("Time Range", f"{self.time[0]} - {self.time[-1]}")] if len(self) else []
        return [("Name", self.name), *time_range, ("Shape", self.shape), ("Unit", self.unit),
                ("Columns", self.columns), ("Size", humanize.naturalsize(self.nbytes))]

    def __summary(self) -> List[Tuple[str, Any]]:
        return [*self.__fields(), ("Meta", self.meta)]

    def _repr_html_(self) -> str:
        return html_repr.card(type(self).__name__, self.name, html_repr.fields(self.__fields()[1:]),
                              self.plot.preview_html(), html_repr.meta_section(self.meta.items()))

    def __repr__(self):
        fields = ", ".join(f"{label}: {value}" for label, value in self.__summary())
        return f"{type(self).__name__}({fields})"

    def _repr_pretty_(self, p, cycle):
        if cycle:
            p.text(f"{type(self).__name__}(...)")
            return
        with p.group(4, f"{type(self).__name__}(", ")"):
            for index, (label, value) in enumerate(self.__summary()):
                p.text("," if index else "")
                p.breakable()
                p.text(f"{label}: ")
                if isinstance(value, str):
                    p.text(value)
                else:
                    p.pretty(value)


def to_dictionary(var: SpeasyVariable, array_to_list=False) -> Dict[str, object]:
    return var.to_dictionary(array_to_list=array_to_list)


def from_dictionary(dictionary: Dict[str, object] or None) -> SpeasyVariable or None:
    return SpeasyVariable.from_dictionary(dictionary)


def from_dataframe(df: "pds.DataFrame") -> SpeasyVariable:
    """Convert a dataframe to SpeasyVariable.

    See Also
    --------
    SpeasyVariable.from_dataframe
    """
    return SpeasyVariable.from_dataframe(df)


def to_dataframe(var: SpeasyVariable) -> "pds.DataFrame":
    """Convert a :class:`~speasy.common.variable.SpeasyVariable` to pandas.DataFrame.

    See Also
    --------
    SpeasyVariable.to_dataframe
    """
    return SpeasyVariable.to_dataframe(var)


def _check_same_sample_shape(variables: List[SpeasyVariable]):
    shapes = {v.shape[1:] for v in variables}
    if len(shapes) > 1:
        raise ValueError(
            f"merge() joins variables in time, so every sample must have the same shape, got {sorted(shapes)}. "
            f"Merge only variables of the same product, or select matching columns first (var[['x', 'y']]).")


def merge(variables: Iterable[SpeasyVariable]) -> Optional[SpeasyVariable]:
    """Merge a list of :class:`~speasy.common.variable.SpeasyVariable` objects.

    Parameters
    ----------
    variables: Iterable[SpeasyVariable]
        Variables to merge together. Each one is released as soon as it is copied into the result, so
        passing an iterator that hands over the only reference keeps the memory peak near the result size.

    Returns
    -------
    SpeasyVariable:
        Resulting variable from merge operation
    """
    variables = [v for v in variables if v is not None]
    if len(variables) == 0:
        return None
    _check_same_sample_shape(variables)
    sorted_var_list = [v for v in variables if len(v.time) > 0]
    if len(sorted_var_list) == 0:
        return SpeasyVariable.reserve_like(variables[0], length=0)
    del variables
    sorted_var_list.sort(key=lambda v: v.time[0])

    # drop variables covered by previous ones
    for prev, current in zip(sorted_var_list[:-1], sorted_var_list[1:]):
        if prev.time[-1] >= current.time[-1]:
            sorted_var_list.remove(current)

    # drop variables covered by next ones
    for current, nxt in zip(sorted_var_list[:-1], sorted_var_list[1:]):
        if nxt.time[0] == current.time[0] and nxt.time[-1] >= current.time[-1]:
            sorted_var_list.remove(current)

    overlaps = [
        np.where(current.time >= nxt.time[0])[0][0]
        if current.time[-1] >= nxt.time[0]
        else -1
        for current, nxt in zip(sorted_var_list[:-1], sorted_var_list[1:])
    ]

    dest_len = int(
        np.sum(
            [
                overlap if overlap != -1 else len(r.time)
                for overlap, r in zip(overlaps, sorted_var_list[:-1])
            ]
        )
    )
    dest_len += len(sorted_var_list[-1].time)

    result = SpeasyVariable.reserve_like(sorted_var_list[0], dest_len)

    pos = 0

    for i, overlap in enumerate(overlaps + [-1]):
        r, sorted_var_list[i] = sorted_var_list[i], None
        frag_len = len(r.time) if overlap == -1 else overlap
        result[pos: (pos + frag_len)] = r[0:frag_len]
        pos += frag_len
    return result


def same_time_axis(variables: List[SpeasyVariable]) -> bool:
    """Check if all variables have the same time axis values and length
    If only one variable is provided, it returns True.

    Parameters
    ----------
    variables : List[SpeasyVariable]
        list of variables to check

    Returns
    -------
    bool
        True if all variables have the same time axis values and length
    """
    if len(variables) < 2:
        return True
    ref_time_axis = variables[0].time
    return all(np.array_equal(var.time, ref_time_axis) for var in variables[1:])
