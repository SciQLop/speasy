"""Which backend holds the inventory: Python objects (the default), or the native store of speasy-inventory-store.

Decided once, on first use: providers build their trees in one or the other when they start.
"""
import logging
from functools import lru_cache
from typing import Optional, Union

from speasy.config import inventories as inventories_cfg

from . import indexes
from .indexes import SpeasyIndex

log = logging.getLogger(__name__)


def is_usable() -> bool:
    try:
        from speasy_inventory_store import NativeStore
    except ImportError:
        return False
    return hasattr(NativeStore, "from_bytes")  # new in 0.3


@lru_cache(maxsize=None)
def is_native() -> bool:
    if inventories_cfg.backend() != "native":
        return False
    if not is_usable():
        log.warning("The native inventory backend needs speasy-inventory-store 0.3 or later, which is not installed: "
                    "using the python backend instead. To install it: pip install 'speasy[native-inventory]'")
        return False
    return True


def growing(root: SpeasyIndex) -> SpeasyIndex:
    """The root to build a provider's tree from: with the native backend, what is attached to it goes to the store."""
    if not is_native():
        return root
    from .native import editable
    return editable(root)


def from_dict(content: dict) -> SpeasyIndex:
    """The tree that indexes.to_dict(version=2) described."""
    if not is_native():
        return indexes.from_dict(content, version=2)
    from . import native
    return native.from_dict(content)


def to_cache(root: SpeasyIndex) -> Union[SpeasyIndex, bytes]:
    if not is_native():
        return root
    from . import native
    try:
        return native.to_bytes(root)
    except ValueError as e:
        log.debug(f"The {root.spz_name()} inventory is cached as Python objects: {e}")
        return root


def from_cache(cached: Union[SpeasyIndex, bytes, None]) -> Optional[SpeasyIndex]:
    """None when it can't be read, e.g. saved by another version of the store: it must then be fetched again."""
    if cached is None or not is_native():
        return cached
    from . import native
    try:
        return native.from_bytes(cached) if isinstance(cached, bytes) else native.editable(cached)
    except ValueError as e:
        log.info(f"Ignoring a cached inventory: {e}")
        return None


def cache_name(name: str) -> str:
    """Each backend has its own: a Speasy using the other one can't read it."""
    return f"{name}_native" if is_native() else name
