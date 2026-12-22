"""Inventory nodes read from the native store (speasy_inventory_store) instead of Python objects.

A provider's finished tree is copied into INVENTORY, one inventory for every provider, which C and C++ programs read
too. Python gets views: instances of a subclass of the real index class, so isinstance, spz_*() and the class's own
methods keep working, whose ``__dict__`` reads the store.

The store never changes once built. The first write to a node gives it a real dict, read from then on: writes work as
on Python objects but stay in Python, C readers don't see them. Only import this module when the backend is native.
"""
import copyreg
from array import array
from collections.abc import MutableMapping
from typing import Callable, Dict, Optional, Sequence, Tuple

from speasy_inventory_store import Inventory, NativeStore

from . import category_of
from .indexes import SpeasyIndex

SPZ_KEYS = ("__spz_type__", "__spz_name__", "__spz_provider__", "__spz_uid__")

INVENTORY = Inventory()


class _Tree:
    """A native store, and the Python side of its nodes."""
    __slots__ = ("native", "classes", "views", "dicts", "fillings", "rows")

    def __init__(self, root: SpeasyIndex):
        self.native = NativeStore()
        self.classes: Dict[str, type] = {}
        self.views: Dict[int, SpeasyIndex] = {}  # one view per node, so that it is the same object on every access
        self.dicts: Dict[int, dict] = {}  # nodes written to
        self.fillings: Dict[int, "_Tree"] = {}  # lazy nodes that loaded: the root of that tree is their content
        self.rows: Dict[str, array] = {}  # rows of the products of each category
        self._add(None, "", root)
        self.native.finish()

    def _add(self, parent, key, node):
        children, meta = _split(node.__dict__)
        kind = node.spz_type()
        if kind not in self.classes:
            self.classes[kind] = node._spz_class()
        row = self.native.add(parent, key, node.spz_name(), kind, node.spz_provider(), node.spz_uid(), meta)
        for name, child in children:
            child_row = self._add(row, name, child)
            category = category_of(type(child))
            if category is not None:
                self.rows.setdefault(category, array("Q")).append(child_row)
        return row

    # setdefault everywhere below: two threads asking for the same thing must get the same object
    def view(self, row: int) -> SpeasyIndex:
        view = self.views.get(row)
        if view is None:
            view = object.__new__(_view_class(self.classes[self.native.kind(row)]))
            object.__setattr__(view, "_spz_tree", self)
            object.__setattr__(view, "_spz_row", row)
            view = self.views.setdefault(row, view)
        return view

    def items(self, row: int) -> dict:
        written = self.dicts.get(row)
        if written is not None:
            return written
        native = self.native
        children = zip(native.child_keys(row), map(self.view, native.children(row)))
        return {**native.meta(row), **dict(children), **dict(zip(SPZ_KEYS, self._identity(row)))}

    def writable(self, row: int) -> dict:
        written = self.dicts.get(row)
        return written if written is not None else self.dicts.setdefault(row, self.items(row))

    def value(self, row: int, key: str):
        written = self.dicts.get(row)
        if written is not None:
            return written[key]
        if key in SPZ_KEYS:
            return self._identity(row)[SPZ_KEYS.index(key)]
        found = self.native.lookup(row, key)
        if found is None:
            raise KeyError(key)
        is_child, value = found
        if is_child:
            return self.view(value)
        if type(value) in (list, dict):  # the caller may change it in place: it must get the same one next time
            return self.writable(row)[key]
        return value

    def has(self, row: int, key: str) -> bool:
        written = self.dicts.get(row)
        if written is not None:
            return key in written
        return key in SPZ_KEYS or isinstance(key, str) and self.native.lookup(row, key) is not None

    def _identity(self, row: int) -> tuple:
        native = self.native
        return native.kind(row), native.name(row), native.provider(row), native.uid(row)


class _NodesByUid(MutableMapping):
    """A dict of nodes by uid, which creates the view of a stored node only when asked for that node.

    Its keys are read on first use, not when mounting: strings of the Python tree, or made while it is still there, would
    keep its memory blocks from being given back."""
    __slots__ = ("_tree", "_rows", "_known")

    def __init__(self, tree: _Tree, rows: Sequence[int] = (), nodes: Optional[dict] = None):
        self._tree, self._rows, self._known = tree, rows, nodes

    @property
    def _nodes(self) -> dict:
        """Rows of the tree, or nodes, by uid."""
        if self._known is None:
            self._known = dict(zip(map(self._tree.native.uid, self._rows), self._rows))
        return self._known

    def __getitem__(self, uid):
        found = self._nodes[uid]
        return self._tree.view(found) if type(found) is int else found

    def __setitem__(self, uid, node):
        self._nodes[uid] = node

    def __delitem__(self, uid):
        del self._nodes[uid]

    def __contains__(self, uid):
        return uid in self._nodes

    def __iter__(self):
        return iter(self._nodes)

    def __len__(self):
        return len(self._nodes)

    def clear(self):
        self._nodes.clear()

    def copy(self) -> "_NodesByUid":
        return self | {}

    def __or__(self, other):
        return _NodesByUid(self._tree, nodes={**self._nodes, **other})

    def __ror__(self, other):
        if not other:
            return _NodesByUid(self._tree, self._rows, None if self._known is None else dict(self._known))
        return _NodesByUid(self._tree, nodes={**other, **self._nodes})

    def __repr__(self):
        return repr(dict(self))


def _split(content) -> Tuple[list, dict]:
    """The children, as (key, node), and the metadata."""
    children, meta = [], {}
    for key, value in content.items():
        if isinstance(value, SpeasyIndex):
            children.append((key, value))
        elif key not in SPZ_KEYS:
            meta[key] = value
    return children, meta


class _NodeDict(MutableMapping):
    """``node.__dict__`` of a view."""
    __slots__ = ("_tree", "_row")

    def __init__(self, tree: _Tree, row: int):
        self._tree, self._row = tree, row

    def __getitem__(self, key):
        return self._tree.value(self._row, key)

    def __setitem__(self, key, value):
        self._tree.writable(self._row)[key] = value

    def __delitem__(self, key):
        del self._tree.writable(self._row)[key]

    def __contains__(self, key):
        return self._tree.has(self._row, key)

    def __iter__(self):
        return iter(self.copy())

    def __len__(self):
        return len(self.copy())

    def items(self):
        return self._tree.items(self._row).items()

    def values(self):
        return self._tree.items(self._row).values()

    def copy(self) -> dict:
        return dict(self._tree.items(self._row))

    def __or__(self, other):
        return self.copy() | dict(other)

    def __ror__(self, other):
        return dict(other) | self.copy()

    def __repr__(self):
        return repr(self._tree.items(self._row))

    def __reduce__(self):
        return dict, (self.copy(),)


class _ViewMixin:
    """Comes before the real index class in the bases of each view class. No __slots__ here: with them, the view class
    gets its own __dict__ descriptor, which hides the property below."""

    def __init_subclass__(cls, **kwargs):
        """Not passed on: SpeasyIndex would register the view class, and trees read from json would be made of views."""

    def _spz_content(self):
        """The tree and row holding the node's content."""
        tree, row = object.__getattribute__(self, "_spz_tree"), object.__getattribute__(self, "_spz_row")
        filling = tree.fillings.get(row)
        return (tree, row) if filling is None else (filling, 0)

    @property
    def __dict__(self):
        return _NodeDict(*self._spz_content())

    @__dict__.setter
    def __dict__(self, content):
        tree, row = self._spz_content()
        tree.dicts[row] = content if type(content) is dict else dict(content)

    def __getattr__(self, key):
        tree, row = self._spz_content()
        try:
            return tree.value(row, key)
        except KeyError:
            pass
        lazy = getattr(super(), "__getattr__", None)  # a lazy index loads, then looks again
        if lazy is not None:
            return lazy(key)
        raise AttributeError(f"{type(self).__name__!r} object has no attribute {key!r}")

    def __setattr__(self, key, value):
        if key == "__dict__":
            object.__setattr__(self, key, value)
        else:
            self.__dict__[key] = value

    def __delattr__(self, key):
        try:
            del self.__dict__[key]
        except KeyError:
            raise AttributeError(key) from None

    def __dir__(self):
        return sorted({*super().__dir__(), *self.__dict__})

    def __reduce__(self):
        # as the real class: a copy is independent, and a pickle loads without the store
        return copyreg._reconstructor, (self._spz_class(), object, None), self.__dict__.copy()

    def _spz_class(self) -> type:
        return type(self).__mro__[2]  # the view class, this mixin, the real class

    def _spz_listing(self):
        tree, row = self._spz_content()
        if row != 0 or tree.dicts or tree.fillings:  # only a whole tree is listed, as it was built
            return None
        return {category: _NodesByUid(tree, rows) for category, rows in tree.rows.items()}

    def _spz_replace_content(self, staging: SpeasyIndex, publish: Callable[[SpeasyIndex], None]) -> None:
        tree, row = object.__getattribute__(self, "_spz_tree"), object.__getattribute__(self, "_spz_row")
        filling = _Tree(staging)
        publish(filling.view(0))
        host = tree.native.segment << 32 | row
        try:
            INVENTORY.fill(host, filling.native)
        except ValueError:
            if INVENTORY.resolve(host) is not None:
                raise
            # Its tree was replaced meanwhile: the node still loads and browses, outside of the current inventory.
        tree.fillings[row] = filling


_VIEW_CLASSES: Dict[type, type] = {}


def _view_class(real: type) -> type:
    found = _VIEW_CLASSES.get(real)
    if found is None:
        found = type(real.__name__, (_ViewMixin, real), {"__module__": real.__module__, "__doc__": real.__doc__,
                                                         "__qualname__": real.__qualname__,
                                                         "__slots__": ("_spz_tree", "_spz_row")})
        found = _VIEW_CLASSES.setdefault(real, found)
    return found


def is_view(node) -> bool:
    return isinstance(node, _ViewMixin)


def mount(root: SpeasyIndex, provider: str) -> SpeasyIndex:
    """Copies a provider's finished tree into INVENTORY, in place of its previous one, and returns the root's view."""
    tree = _Tree(root)
    INVENTORY.attach(provider, tree.native)
    return tree.view(0)


def add_virtual_product(path: Sequence[str], node: SpeasyIndex) -> None:
    """Describes a virtual product in INVENTORY. The node itself, with its callback, stays a Python object."""
    store = NativeStore()
    store.add(None, "", node.spz_name(), node.spz_type(), node.spz_provider(), node.spz_uid(),
              {k: v for k, v in _split(node.__dict__)[1].items() if not k.startswith("__spz_")})
    store.finish()
    INVENTORY.add([key or "_" for key in path], store)
