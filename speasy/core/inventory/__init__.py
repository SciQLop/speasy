from functools import lru_cache
from typing import Callable, Dict, Optional
from .indexes import ParameterIndex, DatasetIndex, TimetableIndex, ComponentIndex, CatalogIndex, SpeasyIndex,TemplatedParameterIndex


_CATEGORIES = {ParameterIndex: "parameters", DatasetIndex: "datasets", TimetableIndex: "timetables",
               ComponentIndex: "components", CatalogIndex: "catalogs"}
CATEGORIES = tuple(_CATEGORIES.values())


@lru_cache(maxsize=None)
def category_of(node_type: type) -> Optional[str]:
    """The ProviderInventory attribute listing nodes of this type: subclasses are listed like their base."""
    return next((_CATEGORIES[t] for t in node_type.__mro__ if t in _CATEGORIES), None)


class ProviderInventory:
    parameters: Dict[str, ParameterIndex]
    datasets: Dict[str, DatasetIndex]
    missions: Dict[str, SpeasyIndex]
    timetables: Dict[str, TimetableIndex]
    catalogs: Dict[str, CatalogIndex]
    components: Dict[str, ComponentIndex]

    def __init__(self):
        self.parameters = {}
        self.datasets = {}
        self.instruments = {}
        self.observatories = {}
        self.missions = {}
        self.timetables = {}
        self.catalogs = {}
        self.components = {}

    def clear(self):
        self.parameters.clear()
        self.datasets.clear()
        self.instruments.clear()
        self.observatories.clear()
        self.missions.clear()
        self.timetables.clear()
        self.catalogs.clear()
        self.components.clear()

    @property
    def _type_lookup(self) -> "_TypeLookup":
        """Kept for SciQLop: 0.14 and older replace _register_nodes with their own version, which uses it."""
        return _TypeLookup(self)

    def _register_nodes(self, node: SpeasyIndex):
        """Depth first with a stack, not recursive: a deep tree would overflow Python's, and a cycle would never end."""
        stack, visited = [node], {}  # visited nodes are kept: the id of a freed one could be reused
        while stack:
            current = stack.pop()
            if not isinstance(current, SpeasyIndex) or id(current) in visited:
                continue
            visited[id(current)] = current
            if current is not node:
                self._file(current)
            stack.extend(reversed(list(current.__dict__.values())))

    def _file(self, node: SpeasyIndex):
        category = category_of(type(node))
        if category is not None:
            getattr(self, category)[node.spz_uid()] = node

    def update(self, root: SpeasyIndex):
        listing = root._spz_listing()
        if listing is None:
            self._register_nodes(root)
        else:
            for category, nodes in listing.items():
                setattr(self, category, getattr(self, category) | nodes)

    def replace_by(self, root: SpeasyIndex):
        """Lists the products of ``root`` instead of the current ones, which other threads see until the new lists
        are complete."""
        new = ProviderInventory()
        new.update(root)
        self.__dict__.update(vars(new))


class _TypeLookup:
    """Maps the type of a node, or of one of its bases, to the function that lists such a node."""

    def __init__(self, inventory: ProviderInventory):
        self._inventory = inventory

    def get(self, node_type: type, default: Optional[Callable] = None) -> Optional[Callable]:
        return default if category_of(node_type) is None else self._inventory._file


class FlatInventories:
    def __init__(self):
        pass
