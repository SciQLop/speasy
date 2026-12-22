try:
    import pysciqlop_cache as sc
except ImportError:  # pragma: no cover - platform-specific (WASM has no wheel)
    # No compiled backend (e.g. WASM/Pyodide): fall back to a no-op store.
    from speasy.core.cache import _noop_cache as sc

from speasy.config import index as index_cfg
from speasy.core.cache.cache import open_store


def _open_index(path: str):
    return sc.Index(path=path)


class SpeasyIndex:
    def __init__(self):
        self._index = open_store(_open_index, index_cfg.path(), "index", open_live=_open_index)

    def get(self, module, key, default=None):
        return self._index.get(f'{module}/{key}', default)

    def set(self, module, key, value):
        self._index[f'{module}/{key}'] = value

    def pop(self, module, key, default=None):
        return self._index.pop(f'{module}/{key}', default)

    def contains(self, module, key):
        return f'{module}/{key}' in self._index
