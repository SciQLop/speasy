"""Virtual products: products computed locally instead of fetched from a web service."""

import difflib
import functools
import threading
import warnings
from typing import Callable, Iterable, Optional
from speasy.config import core as cfg
import appdirs

from ..core.algorithms import fix_name
from ..core.dataprovider import register_provider
from ..core.inventory import ProviderInventory
from ..core.inventory.backend import is_native
from ..core.inventory.indexes import ParameterIndex, SpeasyIndex, make_inventory_node
from ..core.plugins import load_plugin_files
from ..inventories import tree, flat_inventories
from ..products.variable import SpeasyVariable
from ..core.virtual_products.expression import Node, evaluate, with_labels_and_meta
from speasy.core.exceptions import UnknownVirtualProduct, VirtualProductCycleError, VirtualProductTypeError

_root = SpeasyIndex(name="virtual", provider="virtual", uid="virtual")
_flat_inventory = ProviderInventory()
_registration_lock = threading.Lock()

__USER_VP_DIR__ = f'{appdirs.user_data_dir("speasy", "LPP")}/virtual_products'

class _Resolution(threading.local):
    """Paths of the virtual products being computed, outermost first.

    One list per thread: a request made from a thread the callback starts itself begins a new
    chain, so a cycle going through such a thread is not detected.
    """

    def __init__(self):
        self.chain = []


_resolution = _Resolution()

def user_vp_dir():
    """Get the user virtual products directory, any virtual product placed in this directory will be automatically registered

    Returns
    -------
    str
        The user virtual products directory
    """
    return __USER_VP_DIR__


def load_extra_vp():
    load_plugin_files("virtual product", [user_vp_dir(), *cfg.user_vp_extra_dirs.get()])


def _path_to_uid(path: str) -> str:
    """Turn the public path 'virtual/plasma/beta' into the registry uid 'plasma/beta'.

    Empty or blank segments (from //, / / or a trailing /) are dropped; the rest is kept as is.
    """
    if not isinstance(path, str):
        raise TypeError(f"virtual product path must be a str, got {type(path).__name__}")
    provider, _, rest = path.partition('/')
    if provider != 'virtual' or not rest:
        raise ValueError(f"virtual product path must look like 'virtual/<path>', got {path!r}")
    uid = '/'.join(seg for seg in rest.split('/') if seg.strip())
    if not uid:
        raise ValueError(f"virtual product path must look like 'virtual/<path>', got {path!r}")
    return uid


def _call_checked(product_uid: str, callback: Callable, start_time, stop_time,
                  labels: Optional[list] = None, meta: Optional[dict] = None, **kwargs):
    """Call callback(start_time, stop_time, **kwargs) and check it returned a SpeasyVariable or None.

    Shared by both ways of reaching a virtual product: calling the VirtualProduct
    directly, and speasy.get_data() through _VirtualProvider. Also guards against
    virtual products requesting each other endlessly.
    """
    chain = _resolution.chain
    path = f"virtual/{product_uid}"
    if path in chain:
        raise VirtualProductCycleError(_cycle_message(chain + [path]))
    chain.append(path)
    try:
        result = callback(start_time, stop_time, **kwargs)
    finally:
        chain.pop()
    if result is not None and not isinstance(result, SpeasyVariable):
        raise VirtualProductTypeError(f"Virtual product 'virtual/{product_uid}': "
                                      f"{getattr(callback, '__qualname__', callback)} returned "
                                      f"{type(result).__name__}, expected SpeasyVariable or None")
    return with_labels_and_meta(result, labels, meta)


def _cycle_message(chain: list) -> str:
    return (f"Virtual product requested by itself: {' -> '.join(chain)}. A virtual product can't request "
            f"itself, even for another time range; to reuse its computation, call its function directly.")


class VirtualProduct(ParameterIndex):
    """A locally computed product: an inventory node that is also callable.

    Inheriting from ParameterIndex is what lets a single object sit in the inventory tree,
    be passed straight to speasy.get_data() and be called like the function it wraps.
    """

    def __init__(self, name: str, provider: str, uid: str, callback: Callable,
                 meta: Optional[dict] = None, labels: Optional[list] = None):
        super().__init__(name=name, provider=provider, uid=uid, meta=meta)
        self.__spz_callback__ = callback
        self.__spz_labels__ = labels
        self.__spz_meta__ = meta

    def __call__(self, start_time, stop_time, **kwargs):
        return _call_checked(self.spz_uid(), self.__spz_callback__, start_time, stop_time,
                             labels=self.__spz_labels__, meta=self.__spz_meta__, **kwargs)


def _register(product_uid: str, callback: Callable, meta: Optional[dict] = None,
              labels: Optional[list] = None) -> VirtualProduct:
    """Serve callback(start_time, stop_time) as the product 'virtual/<product_uid>'.

    Internal — use register_virtual_product() for the public API.
    Returns the tree leaf, a VirtualProduct wrapping callback.
    """
    with _registration_lock:
        return _register_locked(product_uid, callback, meta, labels)


def _register_locked(product_uid: str, callback: Callable, meta: Optional[dict],
                     labels: Optional[list]) -> VirtualProduct:
    *folders, leaf = [fix_name(seg) for seg in product_uid.split('/')]
    _check_not_reserved((*folders, leaf, *(meta or {})), product_uid)
    parent = _root
    for name in folders:
        _check_not_metadata(parent, name, product_uid)
        parent = make_inventory_node(parent, SpeasyIndex, name, 'virtual', name)
    _check_not_metadata(parent, leaf, product_uid)
    existing = parent.__dict__.get(leaf)
    children = _children(existing)
    _check_not_children(children, meta or {}, product_uid)

    previous = _flat_inventory.parameters.get(product_uid)
    if previous is not None:
        previous = previous.__spz_callback__
        warnings.warn(f"Re-registering 'virtual/{product_uid}': "
                      f"{getattr(previous, '__qualname__', previous)} is replaced by "
                      f"{getattr(callback, '__qualname__', callback)}",
                      stacklevel=4)
    if isinstance(existing, VirtualProduct) and existing.spz_uid() != product_uid:
        warnings.warn(f"'virtual/{product_uid}' and 'virtual/{existing.spz_uid()}' share the tree name "
                      f"'{leaf}': the tree now shows 'virtual/{product_uid}' only",
                      stacklevel=4)
    node = VirtualProduct(name=leaf, provider='virtual', uid=product_uid, callback=callback,
                          meta=dict(meta or {}), labels=labels)
    node.__dict__.update(children)  # before the node is in the tree, where other threads read it
    parent.__dict__[leaf] = node
    _flat_inventory.parameters[product_uid] = node
    if is_native():
        from ..core.inventory.native import add_virtual_product
        add_virtual_product(['virtual', *folders, leaf], node)
    return node


def _children(node: Optional[SpeasyIndex]) -> dict:
    """The products and folders below a node of the tree, by name, without the products given as its meta."""
    if node is None:
        return {}
    return {name: child for name, child in vars(node).items() if not _is_metadata(node, name)}


def _is_metadata(node: SpeasyIndex, name: str) -> bool:
    """True for an attribute that is not a product or a folder below node; a meta value can be a product too."""
    return name in getattr(node, '__spz_meta__', {}) or not isinstance(vars(node)[name], SpeasyIndex)


def _check_not_reserved(names: Iterable[str], product_uid: str):
    """Refuse the names of the attributes and methods every inventory node has, e.g. spz_uid."""
    for name in names:
        if name.startswith('__spz_') or (name.startswith('spz_') and hasattr(VirtualProduct, name)):
            raise ValueError(f"Can't register 'virtual/{product_uid}': '{name}' is reserved by speasy; rename it")


def _check_not_children(children: dict, meta: dict, product_uid: str):
    """Refuse a meta key already used by a product or a folder below: both are attributes of the same node."""
    for name in children.keys() & meta.keys():
        raise ValueError(f"Can't register 'virtual/{product_uid}': its meta key '{name}' is already the name of "
                         f"'virtual/{product_uid}/{name}'; rename one of them")


def _check_not_metadata(parent: SpeasyIndex, name: str, product_uid: str):
    """Refuse a tree name already used by a meta key: both are attributes of the parent node."""
    if name in parent.__dict__ and _is_metadata(parent, name):
        raise ValueError(f"Can't register 'virtual/{product_uid}': '{name}' is already a meta key of "
                         f"'virtual/{parent.spz_uid()}'; rename one of them")


def _as_callback(product: Callable | Node, name: str) -> Callable:
    """The callback to store: an expression receives the request options, a function never sees them."""
    if isinstance(product, Node):
        def evaluate_expression(start_time, stop_time, **kwargs):
            return evaluate(product, start_time, stop_time, name=name, **kwargs)
        return evaluate_expression

    if not callable(product):
        raise TypeError(f"Virtual product '{name}': expected a function or an expression such as 10 * B, "
                        f"got {type(product).__name__}")

    @functools.wraps(product)
    def without_options(start_time, stop_time, **kwargs):
        return product(start_time, stop_time)
    return without_options


def register_virtual_product(path: str, *args: Callable | Node, meta: Optional[dict] = None,
                              labels: Optional[list] = None):
    """Serve a callback(start_time, stop_time) as the product at path, e.g. 'virtual/plasma/beta'.

    Three call forms:
    - register_virtual_product(path, callback) registers callback and returns the tree leaf;
    - register_virtual_product(path, expression) does the same for an expression, e.g. 10 * B;
    - @register_virtual_product(path) does the same as a decorator.
    The tree leaf stays callable and can be passed straight to speasy.get_data().
    meta, if given, becomes attributes of the tree leaf: meta={"units": "nT"} gives leaf.units.
    A product under this leaf can't have the name of one of these attributes.
    labels, if given, overrides the column names of the returned SpeasyVariable.
    """
    uid = _path_to_uid(path)
    if args:
        return _register(uid, _as_callback(args[0], f"virtual/{uid}"), meta, labels)

    def decorator(callback: Callable) -> VirtualProduct:
        return _register(uid, _as_callback(callback, f"virtual/{uid}"), meta, labels)

    return decorator


@register_provider
class _VirtualProvider:
    """Serves virtual products as a registered provider, started by the dispatcher on first use.

    Deliberately not a DataProvider subclass: get_data() is the whole contract the
    dispatcher needs, while DataProvider.__init__ would fetch an inventory through
    the proxy for products that are local by definition.
    """
    NAME = 'virtual'
    ALIASES = ()
    provider_name = NAME

    def get_data(self, product_uid: str, start_time, stop_time, **kwargs):
        # One lookup: the node holds the callback, labels and meta of a single registration.
        node = _flat_inventory.parameters.get(product_uid)
        if node is None:
            raise UnknownVirtualProduct(_unknown_product_message(product_uid))
        return node(start_time, stop_time, **kwargs)


def _unknown_product_message(product_uid: str) -> str:
    with _registration_lock:
        known_uids = list(_flat_inventory.parameters)
    message = f"Unknown virtual product 'virtual/{product_uid}'"
    close_uids = difflib.get_close_matches(product_uid, known_uids, n=3)
    if close_uids:
        message += ". Did you mean " + ", ".join(f"'virtual/{uid}'" for uid in close_uids) + "?"
    return message


def _init_virtual_provider():
    """Plug the virtual products inventory into speasy's inventory trees."""
    tree.__dict__['virtual'] = _root
    flat_inventories.__dict__['virtual'] = _flat_inventory

_init_virtual_provider()
