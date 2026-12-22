"""Which backend holds the inventory: Python objects (the default), or the native store of speasy-inventory-store.

Decided once, on first use: providers build their trees for one or the other when they start.
"""
import logging
from functools import lru_cache

from speasy.config import inventories as inventories_cfg

log = logging.getLogger(__name__)


def is_usable() -> bool:
    try:
        from speasy_inventory_store import Inventory
    except ImportError:
        return False
    return hasattr(Inventory, "add")  # 0.1 can't take virtual products


@lru_cache(maxsize=None)
def is_native() -> bool:
    if inventories_cfg.backend() != "native":
        return False
    if not is_usable():
        log.warning("The native inventory backend needs speasy-inventory-store 0.2 or later, which is not installed: "
                    "using the python backend instead. To install it: pip install 'speasy[native-inventory]'")
        return False
    return True
