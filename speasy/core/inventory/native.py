"""Inventory nodes kept in the native store (speasy_inventory_store) instead of Python objects.

A provider builds its tree straight in a store: attaching a node to a tree moves its content there, and the Python object
becomes a view, an instance of a subclass of the real index class whose ``__dict__`` reads and writes the store. So
isinstance, spz_*() and the class's own methods keep working. mount() then closes the tree and puts it in INVENTORY, one
inventory for every provider, which C and C++ programs read too.

A closed store never changes. The first write to one of its nodes gives it a real dict, read from then on: writes work as
on Python objects but stay in Python, C readers don't see them. Only import this module when the backend is native.
"""
import copyreg
import sys
from collections.abc import MutableMapping
from typing import Callable, Dict, Iterator, Optional, Sequence, Tuple, Union
from weakref import WeakValueDictionary

from speasy_inventory_store import Inventory, NativeStore

from . import CATEGORIES, category_of
from .indexes import __INDEXES_TYPES__, SpeasyIndex, inventory_has_changed

SPZ_KEYS = ("__spz_type__", "__spz_name__", "__spz_provider__", "__spz_uid__")
_FIELDS = dict(zip(SPZ_KEYS, ("kind", "name", "provider", "uid")))

INVENTORY = Inventory()


class _Tree:
    """A native store, and the Python side of its nodes. Built by one thread, then closed and read by all."""
    __slots__ = ("native", "classes", "views", "borrowed", "dicts", "fillings", "_products")

    def __init__(self, native: NativeStore):
        self.native = native
        self.classes: Dict[str, type] = {}
        # One view per node, so that it is the same object on every access. While building, only as long as it is used.
        self.views: Union[WeakValueDictionary, Dict[int, SpeasyIndex]] = WeakValueDictionary()
        self.borrowed: Dict[int, dict] = {}  # while building: lists and dicts given out, which may change in place
        self.dicts: Dict[int, dict] = {}  # once closed: nodes written to
        self.fillings: Dict[int, "_Tree"] = {}  # lazy nodes that loaded: the root of that tree is their content
        self._products: Optional[Dict[str, list]] = None

    def add(self, parent: Optional[int], key: str, node: SpeasyIndex) -> int:
        """Moves a Python node and what is below into the store, or copies them when they are views."""
        children, meta = _split(node.__dict__)
        kind = node.spz_type()
        if kind not in self.classes:
            self.classes[kind] = node._spz_class()
        row = self.native.add(parent, key, node.spz_name(), kind, node.spz_provider(), node.spz_uid(), meta)
        for name, child in children:
            self.add(row, name, child)
        if not is_view(node):
            self._make_view(node, row)
        return row

    def _make_view(self, node: SpeasyIndex, row: int):
        node.__dict__ = {"_spz_tree": self, "_spz_row": row}
        object.__setattr__(node, "__class__", _view_class(type(node)))
        self.views[row] = node

    def close(self):
        """No more changes: other threads and C++ may read it from now on."""
        if not self.native.finished:
            self.write_borrowed()
            self.borrowed = {}
            self.native.finish()
            self.views = dict(self.views)

    def write_borrowed(self):
        for row, values in self.borrowed.items():
            for key, value in values.items():
                self.native.set_meta(row, key, value)

    def set(self, row: int, key: str, value):
        if self.native.finished:
            self.writable(row)[key] = value
        elif key in SPZ_KEYS:
            self.native.set_fields(row, **{_FIELDS[key]: value})
        elif isinstance(value, SpeasyIndex):
            if value is not self._child(row, key):
                self._let_go(row, key)
                self.add(row, key, value)
        else:
            self._let_go(row, key)
            self.native.set_meta(row, key, value)

    def remove(self, row: int, key: str):
        if self.native.finished:
            del self.writable(row)[key]
        else:
            self._let_go(row, key)
            if not self.native.remove(row, key):
                raise KeyError(key)

    def replace(self, row: int, content: dict):
        if self.native.finished:
            self.dicts[row] = content
            return
        for key in [key for key in self.items(row) if key not in SPZ_KEYS and key not in content]:
            self.remove(row, key)
        for key, value in content.items():
            self.set(row, key, value)

    def _child(self, row: int, key: str) -> Optional[SpeasyIndex]:
        is_child, value = self.native.lookup(row, key) or (False, None)
        return self.view(value) if is_child else None

    def _let_go(self, row: int, key: str):
        """Before what is at ``key`` leaves the store: whoever holds a view of it keeps a working Python node."""
        self.borrowed.get(row, {}).pop(key, None)
        is_child, child = self.native.lookup(row, key) or (False, None)
        if is_child:
            rows = list(self._below(child))
            if any(r in self.views for r in rows):
                self._to_python(child)
            for r in rows:
                self.borrowed.pop(r, None)

    def _to_python(self, row: int) -> SpeasyIndex:
        node, content = self.view(row), self.items(row)
        for child in self.native.children(row):
            self._to_python(child)
        object.__setattr__(node, "__class__", node._spz_class())
        node.__dict__ = content
        del self.views[row]
        return node

    def _below(self, row: int) -> Iterator[int]:
        """``row`` and the rows below, depth first."""
        stack = [row]
        while stack:
            row = stack.pop()
            yield row
            stack.extend(reversed(self.native.children(row)))

    def products(self) -> Dict[str, list]:
        """The rows of the products of each category of a closed tree."""
        if self._products is None:
            found: Dict[str, list] = {}
            categories = {kind: category_of(self.class_of(kind)) for kind in map(self.native.kind, self._below(0))}
            for row in self._below(0):
                category = categories[self.native.kind(row)] if row else None
                if category is not None:
                    found.setdefault(category, []).append(row)
            self._products = found
        return self._products

    def class_of(self, kind: str) -> type:
        return self.classes.get(kind) or __INDEXES_TYPES__.get(kind, SpeasyIndex)

    def view(self, row: int) -> SpeasyIndex:
        view = self.views.get(row)
        if view is None:
            view = object.__new__(_view_class(self.class_of(self.native.kind(row))))
            object.__setattr__(view, "_spz_tree", self)
            object.__setattr__(view, "_spz_row", row)
            view = self.views.setdefault(row, view)  # two threads asking for the same node must get the same object
        return view

    def items(self, row: int) -> dict:
        written = self.dicts.get(row)
        if written is not None:
            return written
        native = self.native
        children = zip(native.child_keys(row), map(self.view, native.children(row)))
        return {**native.meta(row), **self.borrowed.get(row, {}), **dict(children),
                **dict(zip(SPZ_KEYS, self._identity(row)))}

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
            if self.native.finished:
                return self.writable(row)[key]
            return self.borrowed.setdefault(row, {}).setdefault(key, value)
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
    """A dict of a tree's nodes by uid, which creates the view of a stored node only when asked for that node."""
    __slots__ = ("_tree", "_category", "_known")

    def __init__(self, tree: _Tree, category: str = "", nodes: Optional[dict] = None):
        self._tree, self._category, self._known = tree, category, nodes

    @property
    def _nodes(self) -> dict:
        """Rows of the tree, or nodes, by uid."""
        if self._known is None:
            rows = self._tree.products().get(self._category, ())
            self._known = dict(zip(map(self._tree.native.uid, rows), rows))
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
            return _NodesByUid(self._tree, self._category, None if self._known is None else dict(self._known))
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
        self._tree.set(self._row, key, value)

    def __delitem__(self, key):
        self._tree.remove(self._row, key)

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
    """Comes before the real index class in the bases of each view class. No __slots__ in either: objects must have the
    same layout as those of the real class, for a node to become a view, or a Python node again."""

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
        tree.replace(row, content if type(content) is dict else dict(content))

    def __getattr__(self, key):
        tree, row = self._spz_content()
        try:
            return tree.value(row, key)
        except KeyError:
            raise AttributeError(f"{type(self).__name__!r} object has no attribute {key!r}") from None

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
        _let_ipython_complete(type(self))  # IPython may have been imported after the class was made
        return sorted({*super().__dir__(), *self.__dict__})

    def __reduce__(self):
        # as the real class: a copy is independent, and a pickle loads without the store
        return copyreg._reconstructor, (self._spz_class(), object, None), self.__dict__.copy()

    def _spz_class(self) -> type:
        return type(self).__mro__[2]  # the view class, this mixin, the real class

    def _spz_listing(self):
        tree, row = self._spz_content()
        if row != 0 or tree.dicts or tree.fillings or not tree.native.finished:  # only a whole tree, as it was built
            return None
        return {category: _NodesByUid(tree, category) for category in CATEGORIES}

    def _spz_staging(self, **fields) -> SpeasyIndex:
        return editable(super()._spz_staging(**fields))

    def _spz_replace_content(self, staging: SpeasyIndex, publish: Callable[[SpeasyIndex], None]) -> None:
        tree, row = object.__getattribute__(self, "_spz_tree"), object.__getattribute__(self, "_spz_row")
        filling = _tree_of(editable(staging))
        filling.close()
        publish(filling.view(0))
        host = tree.native.segment << 32 | row
        try:
            INVENTORY.fill(host, filling.native)
        except ValueError:
            if INVENTORY.resolve(host) is not None:
                raise
            # Its tree was replaced meanwhile: the node still loads and browses, outside of the current inventory.
        tree.fillings[row] = filling


def _lazy_getattr(self, key):
    """For the views of classes that have a __getattr__: a lazy index loads, then looks again."""
    tree, row = self._spz_content()
    try:
        return tree.value(row, key)
    except KeyError:
        pass
    return self._spz_class().__getattr__(self, key)


def _let_ipython_complete(view_class: type) -> None:
    """Without jedi, IPython only completes ``a.b.<tab>`` through classes that have no __getattr__ or that it trusts:
    https://ipython.readthedocs.io/en/stable/config/options/terminal.html#configtrait-Completer.evaluation
    Lazy classes are left out, as with Python objects: following their attributes would download. IPython also trusts
    any class with the same __getattr__ function as a trusted one, hence _lazy_getattr."""
    policies = getattr(sys.modules.get("IPython.core.guarded_eval"), "EVALUATION_POLICIES", {})
    trusted = getattr(policies.get("limited"), "allowed_getattr", None)
    if trusted is not None and view_class.__getattr__ is not _lazy_getattr:
        trusted.add(view_class)


_VIEW_CLASSES: Dict[type, type] = {}


def _view_class(real: type) -> type:
    found = _VIEW_CLASSES.get(real)
    if found is None:
        content = {"__module__": real.__module__, "__doc__": real.__doc__, "__qualname__": real.__qualname__}
        if hasattr(real, "__getattr__"):
            content["__getattr__"] = _lazy_getattr
        found = type(real.__name__, (_ViewMixin, real), content)
        found = _VIEW_CLASSES.setdefault(real, found)
        _let_ipython_complete(found)
    return found


def is_view(node) -> bool:
    return isinstance(node, _ViewMixin)


def _tree_of(root: SpeasyIndex) -> _Tree:
    return object.__getattribute__(root, "_spz_tree")


def editable(root: SpeasyIndex) -> SpeasyIndex:
    """The root of a tree being built in a store: ``root`` itself, whose content moves there if it is a Python node."""
    if is_view(root) and object.__getattribute__(root, "_spz_row") == 0 and not _tree_of(root).native.finished:
        return root
    tree = _Tree(NativeStore())
    return tree.view(tree.add(None, "", root))


def from_dict(content: dict) -> SpeasyIndex:
    """An editable tree from what indexes.to_dict(version=2) gives."""
    return _Tree(NativeStore.from_dict(content, finish=False)).view(0)


def to_bytes(root: SpeasyIndex) -> bytes:
    """Raises ValueError when a value can't be saved, e.g. a datetime."""
    tree = _tree_of(root)
    tree.write_borrowed()
    return tree.native.to_bytes()


def from_bytes(saved: bytes) -> SpeasyIndex:
    """An editable tree. Raises ValueError for damaged data, or data of another version of the store."""
    return _Tree(NativeStore.from_bytes(saved, finish=False)).view(0)


def has_changed(current: SpeasyIndex, new: SpeasyIndex) -> bool:
    """Whether ``new``, still editable, differs from the mounted ``current`` by more than its build date."""
    tree = _tree_of(current)
    if tree.dicts or tree.fillings or not ("build_date" in current.__dict__ and "build_date" in new.__dict__):
        return inventory_has_changed(current, new)
    build_date = new.build_date
    new.build_date = current.build_date
    try:
        return tree.native.to_bytes() != to_bytes(new)
    except ValueError:
        return inventory_has_changed(current, new)
    finally:
        new.build_date = build_date


def mount(root: SpeasyIndex, provider: str) -> SpeasyIndex:
    """Closes a provider's finished tree and puts it in INVENTORY, in place of its previous one."""
    root = editable(root)
    tree = _tree_of(root)
    tree.close()
    INVENTORY.attach(provider, tree.native)
    return root


def add_virtual_product(path: Sequence[str], node: SpeasyIndex) -> None:
    """Describes a virtual product in INVENTORY. The node itself, with its callback, stays a Python object."""
    store = NativeStore()
    store.add(None, "", node.spz_name(), node.spz_type(), node.spz_provider(), node.spz_uid(),
              {k: v for k, v in _split(node.__dict__)[1].items() if not k.startswith("__spz_")})
    store.finish()
    INVENTORY.add([key or "_" for key in path], store)
