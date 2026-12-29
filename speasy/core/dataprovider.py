import logging
from datetime import datetime, timezone
from functools import wraps
from threading import Lock
from typing import Callable, Dict, List, Optional, Tuple

from speasy.core.exceptions import UnknownDataset, UnknownParameter, UnknownProvider
from speasy.core.datetime_range import DateTimeRange
from speasy.core.time import check_time_order
from speasy.core.inventory import ProviderInventory
from speasy.core.inventory.backend import growing, is_native
from speasy.core.inventory.indexes import (DatasetIndex, ParameterIndex,
                                           SpeasyIndex, inventory_has_changed)
from speasy.core.proxy import GetInventory, Proxyfiable, MINIMUM_REQUIRED_PROXY_VERSION
from speasy.inventories import flat_inventories, tree

log = logging.getLogger(__name__)
GET_DATA_ALLOWED_KWARGS = ['product', 'start_time', 'stop_time', 'extra_http_headers', 'progress']
PROVIDERS = {}
# every main and alternative provider name -> provider class, filled by register_provider
_PROVIDER_CLASSES: Dict[str, type] = {}
# a provider may be registered from any thread (by hand, after import) while others list providers
_REGISTRY_LOCK = Lock()


def _alt_names(owner: str, alt_names) -> List[str]:
    # ('cdaweb') without its trailing comma is a str, and iterating it would make every letter an alias
    if isinstance(alt_names, str):
        raise TypeError(f"{owner}: alternative names must be a tuple or a list, got the string {alt_names!r}"
                        " (missing trailing comma?)")
    return list(alt_names)


def _check_declared_name(cls):
    if not getattr(cls, "NAME", None):
        raise ValueError(f"Can't register {cls.__name__}: set a NAME class attribute, "
                         f"e.g. NAME = '{cls.__name__.lower()}'")
    if "NAME" not in vars(cls):
        owner = next(base for base in cls.__mro__ if "NAME" in vars(base))
        raise ValueError(f"Can't register {cls.__name__}: {cls.__name__} inherits NAME {cls.NAME!r} "
                         f"from {owner.__name__}; give it its own NAME")
    # get_data lowercases the provider of an index (provider_and_product), so it only finds lowercase main names
    if cls.NAME != cls.NAME.lower():
        raise ValueError(f"Can't register {cls.__name__}: NAME {cls.NAME!r} must be lowercase")


def register_provider(cls):
    """Class decorator making a data provider known to Speasy under its ``NAME`` and
    ``ALIASES`` class attributes. Atomic: on a name clash nothing is registered."""
    _check_declared_name(cls)
    names = [cls.NAME, *_alt_names(cls.__name__, cls.ALIASES)]
    with _REGISTRY_LOCK:
        if taken := [name for name in names if name in _PROVIDER_CLASSES]:
            raise ValueError(f"Can't register {cls.__name__}: provider name(s) {taken} already taken")
        _PROVIDER_CLASSES.update(dict.fromkeys(names, cls))
    return cls


def registered_providers() -> Dict[str, type]:
    """Main name -> provider class, in registration order, which is also the init order."""
    with _REGISTRY_LOCK:
        classes = list(_PROVIDER_CLASSES.values())
    return {cls.NAME: cls for cls in classes}


def main_provider_name(name: str) -> Optional[str]:
    cls = _PROVIDER_CLASSES.get(name)
    return cls.NAME if cls is not None else None


def provider_class(name: str) -> type:
    """The provider class registered under `name`, a main or alternative name. It is not started."""
    cls = _PROVIDER_CLASSES.get(name)
    if cls is None:
        raise UnknownProvider(f"Unknown provider {name!r}, use one of {sorted(registered_providers())} "
                              f"or one of their alternative names")
    return cls


def provider_names(main_name: str) -> List[str]:
    cls = _PROVIDER_CLASSES[main_name]
    return [cls.NAME, *cls.ALIASES]


def _subclasses(cls):
    for subclass in cls.__subclasses__():
        yield subclass
        yield from _subclasses(subclass)


def unregistered_provider_hint(name: str) -> str:
    """For the "can't find a provider" error: names a DataProvider subclass that declares `name`
    but was never decorated with register_provider, or returns an empty string."""
    forgotten = next((cls for cls in _subclasses(DataProvider)
                      if vars(cls).get("NAME") == name and _PROVIDER_CLASSES.get(name) is not cls), None)
    if forgotten is None:
        return ""
    return f". {forgotten.__name__} declares NAME {name!r} but is not decorated with @register_provider"


class ParameterRangeCheck(object):
    """Reject requests outside the inventory unless a provider expects newer data."""

    def __init__(self, may_have_new_data: Optional[Callable] = None):
        self.may_have_new_data = may_have_new_data

    def __call__(self, get_data: Callable):
        @wraps(get_data)
        def wrapped(wrapped_self, product, start_time, stop_time, **kwargs):
            check_time_order(start_time, stop_time)
            p_range = wrapped_self.parameter_range(product)
            requested = DateTimeRange(start_time, stop_time)
            in_range = p_range.intersect(requested)
            if not in_range and self.may_have_new_data is not None:
                in_range = self.may_have_new_data(wrapped_self, product, p_range, requested)
            if not in_range:
                log.warning(f"You are requesting {product} outside of its definition range {p_range}")
                return None
            return get_data(wrapped_self, product=product, start_time=start_time, stop_time=stop_time, **kwargs)

        return wrapped


def _get_inventory_args(provider_name, **kwargs):
    return {'provider': f"{provider_name}"}


class DataProvider:
    """Base class for all data providers.

    A provider declares its names as class attributes and registers itself with
    :func:`register_provider`, which is all Speasy needs to route requests to it.

    Parameters
    ----------
    provider_name: str or None
        The name of the data provider. Defaults to the ``NAME`` class attribute,
        and must match it when both are given.
    provider_alt_names: List or None
        Alternative names for the data provider, also used to register the provider's inventory as
        valid aliases. Defaults to the ``ALIASES`` class attribute, and must match it when
        both are given.
    inventory_disable_proxy: bool
        If True, the inventory will be fetched directly from the provider, bypassing any proxy settings.
    min_proxy_version: str
        Minimum required version of the proxy server to use for fetching the inventory.
    """
    NAME: Optional[str] = None
    ALIASES: Tuple[str, ...] = ()

    def __init__(self, provider_name: Optional[str] = None, provider_alt_names: Optional[List[str]] = None,
                 inventory_disable_proxy=False, min_proxy_version=MINIMUM_REQUIRED_PROXY_VERSION):
        self.provider_name, self.provider_alt_names = self._resolve_names(provider_name, provider_alt_names)
        self._inventory_disable_proxy = inventory_disable_proxy
        self.flat_inventory = ProviderInventory()
        self._update_lock = Lock()
        self.min_proxy_version = min_proxy_version
        self.update_inventory()
        # Only published once filled: other threads would take an empty inventory for the real one.
        for name in (self.provider_name, *self.provider_alt_names):
            flat_inventories.__dict__[name] = self.flat_inventory
        PROVIDERS[self.provider_name] = self

    @classmethod
    def _resolve_names(cls, provider_name, provider_alt_names) -> Tuple[str, List[str]]:
        if cls.NAME is None:
            if provider_name is None:
                raise TypeError(f"{cls.__name__} needs a provider_name argument or a NAME class attribute")
            return provider_name, _alt_names(cls.__name__, provider_alt_names or [])
        declared = (cls.NAME, _alt_names(cls.__name__, cls.ALIASES))
        given = (provider_name or cls.NAME,
                 _alt_names(cls.__name__, cls.ALIASES if provider_alt_names is None else provider_alt_names))
        if given != declared:
            raise ValueError(f"{cls.__name__} declares its names as {declared}, but was given {given}")
        return declared

    @classmethod
    def request_options(cls, **kwargs) -> dict:
        """The ``get_data`` keyword arguments that change the returned data, defaults filled in, so that two
        requests for the same data give equal dicts. Cache and transport options are left out.

        A classmethod, so it never starts the provider. Override it when ``get_data`` takes such options.
        What it returns must be valid ``get_data`` keyword arguments: a data index replays them to refresh its data."""
        return {}

    def build_inventory(self, root: SpeasyIndex) -> SpeasyIndex:
        """Override this method to build the inventory tree from the public inventory source."""
        raise NotImplementedError("You need to implement the build_inventory method in your DataProvider subclass.")

    @Proxyfiable(request=GetInventory, arg_builder=_get_inventory_args)
    def _inventory(self, provider_name) -> SpeasyIndex:
        root = SpeasyIndex(provider=provider_name, name=provider_name, uid=provider_name,
                           meta={'build_date': datetime.now(tz=timezone.utc).isoformat()})
        return self.build_inventory(growing(root))

    def build_private_inventory(self, root: SpeasyIndex) -> SpeasyIndex:
        """Override this method to add private inventory items that are not fetched from the public inventory source."""
        return root

    def patch_inventory(self, root: SpeasyIndex) -> SpeasyIndex:
        """Override this method to fix the inventory every time one is loaded, built locally or downloaded
        from the proxy. Must be idempotent: it also runs on an already patched tree."""
        return root

    def _update_private_inventory(self, root: SpeasyIndex):
        return self.build_private_inventory(root)

    def update_inventory(self):
        with self._update_lock:
            new_inventory = self._inventory(provider_name=self.provider_name,
                                            disable_proxy=self._inventory_disable_proxy,
                                            min_proxy_version=self.min_proxy_version)
            current = tree.__dict__.get(self.provider_name, SpeasyIndex("", "", ""))
            inventory = self._mounted(new_inventory, current) if is_native() else self._kept(new_inventory, current)
            self.flat_inventory.replace_by(inventory)
            tree.__dict__[self.provider_name] = inventory
            if inventory is not current:
                current.clear()

    def _finished(self, inventory: SpeasyIndex) -> SpeasyIndex:
        inventory = growing(self.patch_inventory(inventory))
        self._update_private_inventory(inventory)
        return inventory

    def _kept(self, new_inventory: SpeasyIndex, current: SpeasyIndex) -> SpeasyIndex:
        return self._finished(new_inventory if inventory_has_changed(current, new_inventory) else current)

    def _mounted(self, new_inventory: SpeasyIndex, current: SpeasyIndex) -> SpeasyIndex:
        """A mounted tree can't change: patches and private products come first."""
        from speasy.core.inventory.native import has_changed, mount
        new_inventory = self._finished(growing(new_inventory))
        if self.provider_name in tree.__dict__ and not has_changed(current, new_inventory):
            return current
        return mount(new_inventory, self.provider_name)

    def _to_dataset_index(self, index_or_str) -> DatasetIndex:
        if type(index_or_str) is str:
            if index_or_str in self.flat_inventory.datasets:
                return self.flat_inventory.datasets[index_or_str]
            else:
                raise UnknownDataset(f"Unknown dataset: {index_or_str}")

        if isinstance(index_or_str, DatasetIndex):
            return index_or_str
        else:
            raise TypeError(f"given dataset {index_or_str} of type {type(index_or_str)} is not a compatible index")

    def _to_parameter_index(self, index_or_str) -> ParameterIndex:
        if type(index_or_str) is str:
            if index_or_str in self.flat_inventory.parameters:
                return self.flat_inventory.parameters[index_or_str]
            else:
                if index_or_str in self.flat_inventory.datasets:
                    raise ValueError(
                        f"Can't directly download a whole dataset from {self.provider_name}, you need to download each parameter separately.")
                else:
                    raise UnknownParameter(f"Unknown parameter: {index_or_str}")

        if isinstance(index_or_str, ParameterIndex):
            return index_or_str
        else:
            raise TypeError(f"given parameter {index_or_str} of type {type(index_or_str)} is not a compatible index")

    def _parameter_range(self, parameter_id: str or ParameterIndex) -> Optional[DateTimeRange]:
        parameter = self._to_parameter_index(parameter_id)
        return DateTimeRange(
            parameter.start_date,
            parameter.stop_date
        )

    def _dataset_range(self, dataset_id: str or DatasetIndex) -> Optional[DateTimeRange]:
        ds = self._to_dataset_index(dataset_id)
        return DateTimeRange(
            ds.start_date,
            ds.stop_date
        )
