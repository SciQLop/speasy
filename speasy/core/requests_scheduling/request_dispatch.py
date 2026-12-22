import functools
import threading
from contextvars import ContextVar
from datetime import datetime
from typing import Iterable, List, Optional, Tuple, Union, overload
import traceback
import warnings

import numpy as np
import logging

from speasy.core.exceptions import UnknownProduct, UnknownProvider
from .. import is_collection, progress_bar
from ..datetime_range import DateTimeRange
from ..time import check_time_order
from ..dataprovider import main_provider_name, provider_names, registered_providers, unregistered_provider_hint
from ..inventory.indexes import (CatalogIndex, ComponentIndex,
                                 DatasetIndex, ParameterIndex,
                                 SpeasyIndex, TimetableIndex)
from ...config import core as core_cfg
from ...products import *
from ... import data_providers  # noqa: F401  (importing it registers the bundled providers)
from ..http import is_server_up
from ..plugins import load_plugins

log = logging.getLogger(__name__)

TimeT = Union[str, datetime, float, np.datetime64]
TimeRangeT = Union[DateTimeRange, Tuple[TimeT, TimeT]]
TimeSerieIndexT = Union[ParameterIndex, ComponentIndex]
TimeRangeCollectionT = Union[TimetableIndex, CatalogIndex, Iterable[Iterable[Union[TimeT]]]]

PROVIDERS = {}
# Provider module attributes (amda, cda, ...) are only set by _safe_init_provider, once the provider has started or
# failed to: until then every access goes through __getattr__, which waits for _init_lock.
_init_lock = threading.RLock()
# Providers being started, by the thread holding _init_lock: their own start may look them up again.
_starting = set()


def _is_server_up(ws_class):
    """Check if the webservice server is up. Will first look for an 'is_server_up' method in the class,
    then for a 'BASE_URL' attribute to use the generic 'is_server_up' function finally returns True if none of these are found.

    Parameters
    ----------
    ws_class : class
        The webservice class to check.
    Returns
    -------
    bool
        True if the server is up, False otherwise.
    """
    if hasattr(ws_class, 'is_server_up'):
        return ws_class.is_server_up()
    elif hasattr(ws_class, 'BASE_URL'):
        return is_server_up(ws_class.BASE_URL)
    return True


def _safe_init_provider(ws_class, names, ignore_disabled_status=False):
    """Initialize a data provider safely, catching exceptions and disabling the provider if initialization fails.

    A no-op if the provider is already initialized, which makes it safe to call again
    later (e.g. from update_inventories()) to retry a provider whose one-shot init on
    first use failed, without re-constructing (and re-fetching the inventory of)
    providers that are already up.

    Parameters
    ----------
    ws_class : class
        The webservice class to initialize.
    names : list of str
        The names under which to register the provider, the first name is considered the main name.
    ignore_disabled_status : bool, optional
        If True, ignore the disabled status from configuration and attempt to initialize the provider anyway.

    Returns
    -------
    None

    Raises
    ------
    RuntimeError
        If the server is not running.
    """
    main_name = names[0]
    with _init_lock:
        if globals().get(main_name) is not None or main_name in _starting:
            return
        _starting.add(main_name)
        provider = None
        try:
            if ignore_disabled_status or not core_cfg.disabled_providers().intersection(set(names)):
                if _is_server_up(ws_class):
                    provider = ws_class()
                else:
                    raise RuntimeError(f'{main_name} is not running')
        except Exception:  # pylint: disable=broad-except
            log.warning(f"Provider {names} initialization failed, disabling provider")
            log.warning(f"Exception: {traceback.format_exc()}")
        finally:
            _starting.discard(main_name)
        globals()[main_name] = provider
        if provider is not None:
            PROVIDERS.update(dict.fromkeys(names, provider))


def init_provider(name: str, ignore_disabled_status=False):
    """Initialize the registered provider `name` (main or alternative name). A no-op if it is already up,
    a retry if its previous init failed, see _safe_init_provider."""
    main_name = main_provider_name(name)
    if main_name is None:
        raise UnknownProvider(f"Unknown provider {name!r}")
    _safe_init_provider(registered_providers()[main_name], provider_names(main_name),
                        ignore_disabled_status=ignore_disabled_status)


def init_providers(ignore_disabled_status=False):
    for main_name in registered_providers():
        init_provider(main_name, ignore_disabled_status=ignore_disabled_status)


def _enabled_provider_names() -> List[str]:
    disabled = core_cfg.disabled_providers()
    return [main_name for main_name in registered_providers() if not disabled.intersection(provider_names(main_name))]


load_plugins("speasy.providers")


def _ensure_provider(name: str):
    """Initialize provider `name` (or an alias) on first use. Failures are not retried here, see init_provider."""
    # PROVIDERS is only filled once a provider is fully built, so a hit can skip the lock and
    # get_data never waits on another provider's (slow) init.
    if (provider := PROVIDERS.get(name)) is not None:
        return provider
    main_name = main_provider_name(name)
    with _init_lock:
        if main_name is not None and main_name not in globals():
            init_provider(main_name)
    return PROVIDERS.get(name)


def __getattr__(name):
    if name in registered_providers():
        _ensure_provider(name)
        return globals().get(name)
    if name.startswith('init_') and main_provider_name(name[len('init_'):]) is not None:
        return functools.partial(init_provider, name[len('init_'):])
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__():
    main_names = registered_providers()
    return sorted({*globals(), *main_names, *(f"init_{main_name}" for main_name in main_names)})


def list_providers() -> List[str]:
    """Names and aliases of the enabled providers, started or not. A provider whose web service is down
    is still listed: it starts, or fails to, on first use."""
    return [name for main_name in _enabled_provider_names() for name in provider_names(main_name)]


@overload
def get_data(product: CatalogIndex, **kwargs) -> Catalog:
    ...


@overload
def get_data(product: TimetableIndex, **kwargs) -> TimeTable:
    ...


@overload
def get_data(product: str, **kwargs) -> TimeTable or Catalog:
    ...


@overload
def get_data(product: DatasetIndex, start_time: TimeT, stop_time: TimeT, **kwargs) -> Dataset or None:
    ...


@overload
def get_data(product: DatasetIndex, time_range: TimeRangeT, **kwargs) -> Dataset or None:
    ...


@overload
def get_data(product: DatasetIndex, time_range: Iterable[TimeRangeT], **kwargs) -> List[Optional[Dataset]] or None:
    ...


@overload
def get_data(product: TimeSerieIndexT, start_time: TimeT, stop_time: TimeT, **kwargs) -> SpeasyVariable or None:
    ...


@overload
def get_data(product: TimeSerieIndexT, time_range: TimeRangeT, **kwargs) -> SpeasyVariable or None:
    ...


@overload
def get_data(product: TimeSerieIndexT, time_range: Iterable[TimeRangeT], **kwargs) -> List[Optional[
    SpeasyVariable]] or None:
    ...


@overload
def get_data(product: TimeSerieIndexT, time_range: TimeRangeCollectionT, **kwargs) -> List[Optional[
    SpeasyVariable]] or None:
    ...


@overload
def get_data(product: Iterable[TimeSerieIndexT], start_time: TimeT, stop_time: TimeT,
             **kwargs) -> List[Optional[SpeasyVariable]] or None:
    ...


@overload
def get_data(product: Iterable[TimeSerieIndexT], time_range: TimeRangeCollectionT, **kwargs) -> List[List[
    Optional[SpeasyVariable]]] or None:
    ...


def _could_be_datetime(value):
    return type(value) in (str, datetime, np.datetime64, float)


def provider_and_product(path_or_product: str or SpeasyIndex) -> (str, str):
    """Breaks given product in two parts: provider and product UID

    Parameters
    ----------
    path_or_product : str or SpeasyIndex
        The product as SpeasyIndex or path as string you want to split
    Returns
    -------
    (str, str)
        the provider UID and the product UID
    """
    if isinstance(path_or_product, SpeasyIndex):
        return path_or_product.spz_provider().lower(), path_or_product.spz_uid()
    elif type(path_or_product) is str:
        if '/' in path_or_product:
            provider_uid, product_uid = path_or_product.split('/', 1)
            return provider_uid, product_uid
        else:
            raise UnknownProduct(f"Given string does not look like a path {path_or_product}")
    raise TypeError(
        f"Wrong type for {path_or_product}, expecting a string or a SpeasyIndex, got {type(path_or_product)}")


def _scalar_get_data(index, *args, **kwargs):
    provider_uid, product_uid = provider_and_product(index)
    if _ensure_provider(provider_uid) is not None:
        return PROVIDERS[provider_uid].get_data(product_uid, *args, **kwargs)
    raise UnknownProvider(f"Can't find a provider for {index}{_unavailable_provider_hint(provider_uid)}")


def _unavailable_provider_hint(name: str) -> str:
    main_name = main_provider_name(name)
    if main_name is None:
        return unregistered_provider_hint(name)
    if core_cfg.disabled_providers().intersection(provider_names(main_name)):
        return (f". Provider {main_name!r} is disabled, remove it and its aliases from the [core] disabled_providers"
                " setting or the SPEASY_CORE_DISABLED_PROVIDERS environment variable to enable it")
    return (f". Provider {main_name!r} failed to start, see the warning logged when it was first used;"
            " once its web service is reachable, call speasy.update_inventories() to retry")


def _get_catalog_or_timetable(index, **kwargs):
    return _get_one(index, **kwargs)


# The DataIndex a `with DataIndex(...)` block made active: every request goes through it. A ContextVar, so it only
# applies to the thread (or async task) that entered the block, and is restored when the block ends.
active_data_index: ContextVar = ContextVar("active_data_index", default=None)


def _get_one(index, *time_range, **kwargs):
    data_index = active_data_index.get()
    if data_index is not None:
        return data_index.serve(index, *time_range, **kwargs)
    return _scalar_get_data(index, *time_range, **kwargs)


def _get_timeserie(index, start, stop, **kwargs):
    check_time_order(start, stop)
    return _warn_if_unsorted(_get_one(index, start, stop, **kwargs), index)


def _warn_if_unsorted(result, index):
    if isinstance(result, SpeasyVariable) and np.any(np.diff(result.time) < np.timedelta64(0, 'ns')):
        warnings.warn(f"{index if isinstance(index, str) else repr(index)}: the time axis is not sorted, as "
                      f"served by its source. Sort it with var[np.argsort(var.time)] if you need it ordered.",
                      UserWarning)
    return result


def _get_timeserie1(index, dtrange, **kwargs):
    return _get_timeserie(index, dtrange[0], dtrange[1], **kwargs)


def _get_timeserie2(index, start, stop, **kwargs):
    return _get_timeserie(index, start, stop, **kwargs)


def _compile_args(*args, **kwargs):
    if len(args) == 0:
        if 'product' in kwargs:
            args = [kwargs.pop('product')]
    if len(args) == 1:
        if 'start_time' in kwargs and 'stop_time' in kwargs:
            args += [kwargs.pop('start_time'), kwargs.pop('stop_time')]
        elif 'time_range' in kwargs:
            args += [kwargs.pop('time_range')]
    return args, kwargs


def _is_dtrange(value):
    return type(value) is DateTimeRange or (
        hasattr(value, '__len__') and len(value) == 2 and _could_be_datetime(value[0]) and _could_be_datetime(value[1]))


def get_data(*args, **kwargs) -> MaybeAnyProduct:
    """Retrieve requested product(s).
    Speasy gives access to two kind of products, time-dependent products such as physical measurements or trajectories
    and products such as timetables or event catalogs. So depending on which product you want to retrieve :func:`speasy.get_data`
    accepts different sets of arguments:

    - For time-independent products:

    .. highlight:: python
    .. code-block:: python

        get_data(product_or_products, **kwargs)

    - For time-dependent products:

    .. highlight:: python
    .. code-block:: python

        get_data(product_or_products, start_time, stop_time, **kwargs)
        get_data(product_or_products, datetime_range_or_datetime_range, **kwargs)

    Since get_data accepts both at the same time a list of products and a list of ranges, it will always iterate first
    on products then on datetime ranges. In other words, all products will be retrieved for all given datetime ranges.

    Parameters
    ----------
    args :
        Either a time independent or a list of time independent indexes or any combination of time dependent or list of
        time dependent indexes plus a datetime range or a list of datetime ranges. See examples below for more details.
    kwargs :
        For webservice specific keyword arguments check :doc:`/user/data_providers`.

        - disable_proxy: bool
            ignore proxy configuration and always bypass proxy server when True (default: False).
        - disable_cache: bool
            ignore cache content when True (default: False).
        - force_refresh: bool
            download again even when the cache is up to date, and store the result in the cache when True
            (default: False). It always bypasses the proxy server, which is shared by every user.
        - progress: bool
            show progress bar when True (default: False).

    Returns
    -------
        requested product(s) according to given parameters, either a single product or a collection of products.

    Examples
    --------

    - A simple parameter request on a single tile range:

    >>> import speasy as spz
    >>> spz.get_data("amda/imf_gsm", "2016-10-10", "2016-10-11")
    SpeasyVariable(...)


    - Same with a catalog using Speasy dynamic inventory:

    >>> import speasy as spz
    >>> amda_catalogs = spz.inventories.tree.amda.Catalogs
    >>> spz.get_data(amda_catalogs.SharedCatalogs.EARTH.model_regions_plasmas_cluster_2005)
    <Catalog: model_regions_plasmas_cluster_2005 | 27244 events>

    - You can also request a collection of catalogs:

    >>> import speasy as spz
    >>> amda_catalogs = spz.inventories.tree.amda.Catalogs
    >>> spz.get_data([amda_catalogs.SharedCatalogs.EARTH.model_regions_plasmas_cluster_2005,
    ...               amda_catalogs.SharedCatalogs.EARTH.model_regions_plasmas_mms_2019])
    [<Catalog: model_regions_plasmas_cluster_2005 | 27244 events>, <Catalog: model_regions_plasmas_mms_2019 | 12691 events>]

    - You can also request a parameter for several intervals:

    >>> import speasy as spz
    >>> spz.get_data("amda/imf_gsm", [["2016-10-10", "2016-10-11"],
    ...                               ["2017-10-10", "2017-10-11"]])
    [SpeasyVariable(...), SpeasyVariable(...)]

    - Several products on a single interval:

    >>> import speasy as spz
    >>> spz.get_data(["amda/imf_gsm", spz.inventories.tree.ssc.Trajectories.wind],
    ...              "2016-10-10", "2016-10-11")
    [SpeasyVariable(...), SpeasyVariable(...)]

    - Several products for several time ranges:

    >>> import speasy as spz
    >>> data= spz.get_data(["amda/imf_gsm",
    ...                  spz.inventories.tree.ssc.Trajectories.wind],
    ...              [["2016-10-10", "2016-10-11"],
    ...               ["2017-10-10", "2017-10-11"]])
    >>> len(data), len(data[0])
    (2, 2)

    - A catalog or a timetable can also be used as time ranges collection to download a product:

    >>> import speasy as spz
    >>> amda_shared_tt = spz.inventories.tree.amda.TimeTables.SharedTimeTables
    >>> mex_inventory = spz.inventories.tree.amda.Parameters.MEX
    >>> mgs_inventory = spz.inventories.tree.amda.Parameters.MGS
    >>> conj_mex_mgs = spz.get_data(amda_shared_tt.MARS.conjonctions_mex_mgs_2004_0)
    >>> data = spz.get_data(
    ...                     [mex_inventory.ELS.mex_els_all.mex_els_spec,
    ...                      mgs_inventory.MAG.mgs_mag_mso.b_mgs_mso],
    ...                     conj_mex_mgs)
    >>> len(data), len(data[0])
    (2, 28)

    - Can even pass a CatalogIndex or a TimeTableIndex directly:

    >>> import speasy as spz
    >>> amda_shared_tt = spz.inventories.tree.amda.TimeTables.SharedTimeTables
    >>> mex_inventory = spz.inventories.tree.amda.Parameters.MEX
    >>> mgs_inventory = spz.inventories.tree.amda.Parameters.MGS
    >>> data = spz.get_data(
    ...                     [mex_inventory.ELS.mex_els_all.mex_els_spec,
    ...                      mgs_inventory.MAG.mgs_mag_mso.b_mgs_mso],
    ...                     amda_shared_tt.MARS.conjonctions_mex_mgs_2004_0)
    >>> len(data), len(data[0])
    (2, 28)

    """
    args, kwargs = _compile_args(*args, **kwargs)
    if len(args) == 0:
        raise ValueError("You must at least provide a product to retrieve")

    product = args[0]
    if is_collection(product) and not isinstance(product, SpeasyIndex):
        return list(map(lambda p: get_data(p, *args[1:], **kwargs), progress_bar(leave=True, **kwargs)(product)))

    if len(args) == 1:
        return _get_catalog_or_timetable(*args, **kwargs)
    if len(args) == 2:
        t_range = args[1]
        if _is_dtrange(t_range):
            return _get_timeserie1(*args, **kwargs)
        if is_collection(t_range):
            return list(
                map(lambda r: get_data(product, r, *args[2:], **kwargs),
                    progress_bar(leave=False, **kwargs)(t_range)))
        return get_data(product, get_data(t_range), *args[2:], **kwargs)
    if len(args) == 3:
        return _get_timeserie2(*args, **kwargs)
