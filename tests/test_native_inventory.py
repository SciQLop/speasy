"""The inventory backends must be interchangeable: whatever a tree of Python objects accepts, nodes read from the native
store accept too, writes included."""
import copy
import os
import pickle
import subprocess
import sys
import textwrap
import threading

import pytest

pytest.importorskip("speasy_inventory_store")

import speasy as spz  # noqa: E402
from speasy.core.hapi import inventory as hapi_inventory  # noqa: E402
from speasy.core.hapi.inventory import HapiDatasetIndex, HapiServerIndex, load_into  # noqa: E402
from speasy.core.inventory import ProviderInventory, backend, native  # noqa: E402
from speasy.core.inventory.indexes import (__INDEXES_TYPES__, CatalogIndex, ComponentIndex, DatasetIndex,  # noqa: E402
                                           ParameterIndex, SpeasyIndex, from_dict, inventory_has_changed,
                                           make_inventory_node, to_dict)

pytestmark = pytest.mark.skipif(not backend.is_usable(), reason="needs a store with add() and remove()")


class Marker:
    """A value the store can't hold natively."""


MARKER = Marker()


def build_tree():
    root = SpeasyIndex("p", "p", "p", meta={"build_date": "2026"})
    mission = make_inventory_node(root, SpeasyIndex, "MMS", "p", "mms", description="A mission")
    ds = make_inventory_node(mission, DatasetIndex, "ds", "p", "ds", start_date="2020-01-01", stop_date="2021-01-01")
    b = make_inventory_node(ds, ParameterIndex, "b", "p", "ds/b", units="nT", shape=[3], fill=float("inf"), n=4,
                            nested={"a": [1, 2]}, marker=MARKER, pair=(1, 2), nothing=None, ok=True)
    make_inventory_node(b, ComponentIndex, "bx", "p", "ds/b0")
    make_inventory_node(root, CatalogIndex, "cat", "p", "cat")
    return root


@pytest.fixture(params=["python", "native", "building"])
def tree(request):
    """A tree of each backend, and one still being built in the store."""
    root = build_tree()
    if request.param == "native":
        return native.mount(root, "test_provider")
    return native.editable(root) if request.param == "building" else root


@pytest.fixture
def view():
    return native.mount(build_tree(), "test_provider")


def test_reads_like_python_objects(tree):
    b = tree.MMS.ds.b
    assert isinstance(b, ParameterIndex)
    assert type(b).__name__ == "ParameterIndex"
    assert (b.spz_name(), b.spz_uid(), b.spz_provider(), b.spz_type()) == ("b", "ds/b", "p", "ParameterIndex")
    assert b.units == "nT"
    assert b.nested == {"a": [1, 2]}
    assert b.pair == (1, 2)
    assert b.marker is MARKER
    assert b.nothing is None
    assert b.ok is True
    assert type(b.n) is int
    assert tree.MMS.ds.b is b
    assert list(tree.MMS.ds) == [b]
    assert "ds/b" in tree.MMS.ds
    assert set(vars(b)) == set(vars(build_tree().MMS.ds.b))
    assert "units" in dir(b)
    assert not hasattr(b, "nope")
    assert repr(b) == "<ParameterIndex: b>"
    assert "nT" in b._repr_html_()


def test_equals_the_python_tree(tree):
    assert tree == build_tree()
    assert build_tree() == tree
    assert not inventory_has_changed(tree, build_tree())
    assert to_dict(tree, version=2) == to_dict(build_tree(), version=2)


def test_a_node_equals_itself_whatever_its_metadata(tree):
    make_inventory_node(tree, ParameterIndex, "with_nan", "p", "with_nan", FILLVAL=[float("nan")])
    mounted = native.mount(tree, "with_nan") if native.is_view(tree) else tree
    same = mounted
    assert mounted == same
    assert mounted.with_nan == same.with_nan


def test_keeps_the_order_of_metadata_and_children(tree):
    def order(node):
        items = [(k, isinstance(v, SpeasyIndex)) for k, v in node.__dict__.items() if not k.startswith("__spz_")]
        return [k for k, child in items if child], [k for k, child in items if not child]

    assert order(tree.MMS.ds.b) == order(build_tree().MMS.ds.b)
    assert order(tree) == order(build_tree())


def test_set_and_delete_attributes(tree):
    b = tree.MMS.ds.b
    b.units = "T"
    b.mine = 1
    del b.n
    again = tree.MMS.ds.b
    assert again.units == "T"
    assert again.mine == 1
    assert vars(again)["mine"] == 1
    assert not hasattr(again, "n")
    assert "n" not in vars(again)
    with pytest.raises(AttributeError):
        del b.n
    assert tree != build_tree()


def test_write_through_the_dict(tree):
    b = tree.MMS.ds.b
    d = b.__dict__
    d["units"] = "T"
    d.update(mine=1)
    d.setdefault("other", 2)
    popped, missing = d.pop("n"), d.pop("n", "gone")
    assert popped == 4
    assert missing == "gone"
    assert (b.units, b.mine, b.other) == ("T", 1, 2)
    assert not hasattr(b, "n")
    assert d["units"] == "T"
    assert "n" not in d
    assert len(d) == len(list(d)) == len(dict(d))
    assert {**d}["mine"] == 1
    assert (d | {"x": 1})["x"] == 1
    assert d.copy() == dict(d)


def test_mutating_a_value_in_place_is_kept(tree):
    tree.MMS.ds.b.shape.append(4)
    tree.MMS.ds.b.nested["b"] = 1
    assert tree.MMS.ds.b.shape == [3, 4]
    assert tree.MMS.ds.b.nested == {"a": [1, 2], "b": 1}


def test_add_and_remove_children(tree):
    ds = tree.MMS.ds
    c = make_inventory_node(ds, ParameterIndex, "c", "p", "ds/c", units="eV")
    assert tree.MMS.ds.c is c
    assert [p.spz_name() for p in tree.MMS.ds] == ["b", "c"]
    flat = ProviderInventory()
    flat.update(tree)
    assert set(flat.parameters) == {"ds/b", "ds/c"}
    assert set(flat.components) == {"ds/b0"}
    del ds.__dict__["b"]
    assert [p.spz_name() for p in tree.MMS.ds] == ["c"]


def listed(root):
    flat = ProviderInventory()
    flat.update(root)
    return flat


def test_listing_products_by_uid(tree):
    flat = listed(tree)
    assert list(flat.parameters) == ["ds/b"]
    assert list(flat.datasets) == ["ds"]
    assert list(flat.catalogs) == ["cat"]
    assert flat.parameters["ds/b"] is tree.MMS.ds.b
    assert list(flat.datasets.values()) == [tree.MMS.ds]
    assert "ds/b" in flat.parameters
    assert "nope" not in flat.parameters
    assert flat.parameters.get("nope") is None
    assert len(flat.components) == 1
    assert not flat.timetables
    assert flat.parameters == {"ds/b": tree.MMS.ds.b}


def test_a_listing_can_be_changed_and_merged(tree):
    flat, other = listed(tree), ParameterIndex("o", "p", "o")
    flat.parameters["o"] = other
    assert flat.parameters["o"] is other
    assert list(flat.parameters) == ["ds/b", "o"]
    del flat.parameters["ds/b"]
    assert list(listed(tree).parameters) == ["ds/b"]  # each listing is independent
    for merged in (listed(tree).parameters | {"o": other}, {**listed(tree).parameters, "o": other}):
        assert dict(merged) == {"ds/b": tree.MMS.ds.b, "o": other}
    assert dict({"o": other} | listed(tree).parameters) == {"ds/b": tree.MMS.ds.b, "o": other}
    flat.clear()
    assert not flat.parameters
    assert not flat.datasets
    assert listed(tree).parameters


def test_listing_sees_what_was_written_since(tree):
    tree.MMS.ds.__dict__["b"] = ParameterIndex("b2", "p", "ds/b2")
    assert list(listed(tree).parameters) == ["ds/b2"]
    assert not listed(tree).components


def test_mounting_and_listing_create_no_python_node(view):
    flat = listed(view)
    built = view._spz_tree.views
    assert list(built) == [0]
    assert "ds/b" in flat.parameters
    assert len(flat.parameters) == 1
    assert list(built) == [0]
    assert flat.parameters["ds/b"].units == "nT"
    assert len(built) == 2


def test_writes_keep_the_identity_of_children(tree):
    ds = tree.MMS.ds
    b = ds.b
    ds.mine = 1
    assert ds.b is b


def test_replace_the_whole_dict(tree):
    b = tree.MMS.ds.b
    b.__dict__ = {**b.__dict__, "units": "T"}
    assert tree.MMS.ds.b.units == "T"
    assert b.spz_uid() == "ds/b"


def test_clear_empties_the_node(tree):
    tree.clear()
    assert not hasattr(tree, "MMS")
    assert tree.spz_name() == "p"


def test_node_of_a_node_can_be_renamed(tree):
    tree.MMS.__spz_name__ = "Magnetospheric"
    assert tree.MMS.spz_name() == "Magnetospheric"


@pytest.mark.parametrize("duplicate", [lambda n: pickle.loads(pickle.dumps(n)), copy.deepcopy],
                         ids=["pickle", "deepcopy"])
def test_copies_are_plain_python_nodes(view, duplicate):
    view.MMS.ds.b.units = "T"
    del view.MMS.ds.b.marker  # compares by identity
    twin = duplicate(view)
    assert type(twin) is SpeasyIndex
    assert type(twin.MMS.ds.b) is ParameterIndex
    assert twin == view
    assert twin.MMS.ds.b.units == "T"
    twin.MMS.ds.b.units = "G"
    assert view.MMS.ds.b.units == "T"


def test_pickles_load_without_the_store(view):
    del view.MMS.ds.b.marker
    code = ("import sys, pickle; sys.modules['speasy_inventory_store'] = None\n"
            "print(pickle.load(sys.stdin.buffer).MMS.ds.b.units)")
    out = subprocess.run([sys.executable, "-c", code], input=pickle.dumps(view), capture_output=True, check=True)
    assert out.stdout.strip() == b"nT"


def test_views_dont_replace_the_registered_index_classes(view):
    assert view.MMS.ds.b
    assert __INDEXES_TYPES__["ParameterIndex"] is ParameterIndex
    assert type(from_dict(to_dict(view, version=2), version=2).MMS.ds) is DatasetIndex


def test_concurrent_writes_are_all_kept(tree):
    b = tree.MMS.ds.b
    start = threading.Barrier(16)

    def write(i):
        start.wait()
        setattr(b, f"k{i}", i)

    threads = [threading.Thread(target=write, args=(i,)) for i in range(16)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert all(getattr(b, f"k{i}") == i for i in range(16))


class TestBuilding:
    """Providers build their tree as with Python objects, but straight in the store."""

    @pytest.fixture
    def root(self):
        return native.editable(SpeasyIndex("p", "p", "p", meta={"build_date": "2026"}))

    def test_a_node_attached_to_the_tree_stays_usable(self, root):
        ds = DatasetIndex("ds", "p", "ds")
        b = ParameterIndex("b", "p", "ds/b", meta={"units": "nT"})
        ds.__dict__["b"] = b
        root.ds = ds
        assert root.ds is ds
        assert ds.b is b
        assert native.is_view(b)
        ds.title, b.units = "a", "T"
        ds.c = ParameterIndex("c", "p", "ds/c")
        root = native.mount(root, "test_provider")
        assert root.ds is ds
        assert root.ds.b is b
        assert [p.spz_uid() for p in root.ds] == ["ds/b", "ds/c"]
        assert root.ds.title == "a"
        assert root.ds.b.units == "T"
        assert find("test_provider", "ds", "c")
        assert dict(native.INVENTORY.search("units:T"))

    def test_nodes_are_not_kept_in_python(self, root):
        for i in range(100):
            make_inventory_node(root, ParameterIndex, f"b{i}", "p", f"b{i}", units="nT")
        assert len(native._tree_of(root).views) <= 2
        assert root.b7.units == "nT"

    def test_values_changed_in_place_reach_the_store(self, root):
        root.shape = [3]
        root.shape.append(4)
        assert root.shape == [3, 4]
        assert vars(root)["shape"] == [3, 4]
        assert native.from_bytes(native.to_bytes(root)).shape == [3, 4]
        native.mount(root, "test_provider")
        assert native._tree_of(root).native.meta(0)["shape"] == [3, 4]

    def test_a_node_taken_out_is_a_python_node_again(self, root):
        ds = make_inventory_node(root, DatasetIndex, "ds", "p", "ds", title="a")
        b = make_inventory_node(ds, ParameterIndex, "b", "p", "ds/b", units="nT")
        popped = root.__dict__.pop("ds")
        assert popped is ds
        assert not hasattr(root, "ds")
        assert type(ds) is DatasetIndex
        assert type(b) is ParameterIndex
        assert ds.b is b
        assert ds.title == "a"
        assert b.units == "nT"
        root.moved = ds
        assert root.moved is ds
        assert native.is_view(b)
        assert root.moved.b is b

    def test_a_replaced_node_keeps_its_content(self, root):
        old = make_inventory_node(root, ParameterIndex, "b", "p", "old", units="nT")
        new = make_inventory_node(root, ParameterIndex, "b", "p", "new", force=True)
        assert root.b is new
        assert new.spz_uid() == "new"
        assert not hasattr(new, "units")
        assert type(old) is ParameterIndex
        assert old.units == "nT"
        assert old.spz_uid() == "old"
        root.b = 3
        assert root.b == 3
        assert new.spz_uid() == "new"

    def test_one_node_at_two_places_is_copied(self, root):
        b = root.b = ParameterIndex("b", "p", "b", meta={"units": "nT"})
        root.twin = b
        assert root.b is b
        assert root.twin is not b
        assert root.twin == b

    def test_a_new_store_from_a_node_of_another(self, root, view):
        root.ds = view.MMS.ds
        assert root.ds == view.MMS.ds
        assert root.ds is not view.MMS.ds
        assert view.MMS.ds.b.units == "nT"

    def test_from_dict_and_bytes_give_the_same_tree(self, tree):
        del tree.MMS.ds.b.marker
        content = to_dict(tree, version=2)
        rebuilt = native.from_dict(content)
        assert rebuilt == tree
        assert isinstance(rebuilt.MMS.ds.b, ParameterIndex)
        again = native.from_bytes(native.to_bytes(rebuilt))
        assert to_dict(again, version=2) == content
        again.MMS.ds.c = ParameterIndex("c", "p", "ds/c")
        assert list(listed(native.mount(again, "test_provider")).parameters) == ["ds/b", "ds/c"]

    def test_what_changed(self, root):
        def same():
            return native.from_bytes(native.to_bytes(root))
        root.shape, root.fill = [1], float("nan")
        new, other, later = same(), same(), same()
        root = native.mount(root, "test_provider")
        other.shape = [2]
        later.build_date = "2027"
        assert not native.has_changed(root, new)
        assert native.has_changed(root, other)
        assert not native.has_changed(root, later)
        assert later.build_date == "2027"
        root.mine = 1
        assert native.has_changed(root, new)


def find(*path):
    node = 0
    for key in path:
        node = native.INVENTORY.find_child(node, key)
        assert node is not None, path
    return node


def test_a_mounted_tree_is_in_the_shared_inventory(view):
    assert find("test_provider", "MMS", "ds", "b") in dict(native.INVENTORY.search("MMS nT"))


class TestLazyNodes:
    @pytest.fixture
    def lazy(self, monkeypatch):
        """A server node, whose datasets load on access, mounted in the inventory; and what it published."""
        published = []
        hapi_inventory._failed_loads.clear()

        def load_server(node):
            def fill(staging):
                staging.about = "a server"
                staging.__dict__["ds"] = HapiDatasetIndex("ds", "lazy", "srv/ds", meta={"hapi_loaded": False})
            load_into(node, fill, publish=published.append)

        def load_dataset(node):
            load_into(node, lambda s: make_inventory_node(s, ParameterIndex, "x", "lazy", "srv/ds/x"),
                      publish=published.append)

        monkeypatch.setattr(HapiServerIndex, "loader", load_server)
        monkeypatch.setattr(HapiDatasetIndex, "loader", load_dataset)
        root = SpeasyIndex("lazy", "lazy", "lazy")
        root.srv = HapiServerIndex("srv", "lazy", "srv", meta={"hapi_loaded": False, "x_url": "u"})
        return native.mount(root, "lazy"), published

    def test_they_load_in_place(self, lazy):
        root, published = lazy
        srv = root.srv
        assert srv.about == "a server"
        assert srv.x_url == "u"
        assert root.srv is srv
        assert [p.spz_uid() for p in srv.ds] == ["srv/ds/x"]
        assert find("lazy", "srv", "ds", "x")
        assert published[0].__dict__["ds"] is srv.ds
        assert published[1].__dict__["x"] is srv.ds.x

    def test_edits_made_before_loading_are_kept(self, lazy):
        root, _ = lazy
        root.srv.mine = 1
        assert root.srv.about == "a server"
        assert root.srv.mine == 1
        root.srv.mine = 2
        assert root.srv.mine == 2

    def test_a_node_of_a_replaced_tree_still_loads(self, lazy):
        root, _ = lazy
        srv = root.srv
        native.mount(SpeasyIndex("lazy", "lazy", "lazy"), "lazy")
        assert srv.about == "a server"
        assert srv.ds.x.spz_uid() == "srv/ds/x"
        assert native.INVENTORY.children(find("lazy")) == []

    def test_a_failed_load_leaves_the_node_untouched(self, lazy, monkeypatch):
        def broken(node):
            raise OSError("down")
        monkeypatch.setattr(HapiServerIndex, "loader", broken)
        root, _ = lazy
        assert not hasattr(root.srv, "about")
        assert root.srv.x_url == "u"


def run(code, **env):
    return subprocess.run([sys.executable, "-c", textwrap.dedent(code)], capture_output=True, text=True,
                          env={**os.environ, "SPEASY_SKIP_INIT_PROVIDERS": "1", **env})


VIRTUAL = """
    import speasy as spz
    from speasy.core.inventory import native
    from speasy.virtual_products import register_virtual_product

    def beta(start, stop):
        return None

    def find(*path):
        node = 0
        for key in path:
            node = None if node is None else native.INVENTORY.find_child(node, key)
        return node

    leaf = register_virtual_product("virtual/plasma/beta", beta, meta={"units": "1"})
    assert leaf is spz.inventories.tree.virtual.plasma.beta and leaf(1, 2) is None
    node = find("virtual", "plasma", "beta")
    assert node in dict(native.INVENTORY.search("plasma beta"))
    register_virtual_product("virtual/plasma/alpha", beta)
    assert find("virtual", "plasma", "beta") == node  # the others don't move
    register_virtual_product("virtual/plasma/beta", beta, meta={"units": "nT"})
    plasma = find("virtual", "plasma")
    assert [native.INVENTORY.key(c) for c in native.INVENTORY.children(plasma)] == ["beta", "alpha"]
    assert native.INVENTORY.search("units:nT")
    leaf.mine = 1
    assert leaf.mine == 1
"""


def test_virtual_products_join_the_store_when_registered():
    out = run(VIRTUAL, SPEASY_INVENTORIES_BACKEND="native")
    assert out.returncode == 0, out.stderr


def test_the_python_backend_is_the_default_and_never_loads_the_store():
    env = {k: v for k, v in os.environ.items() if k != "SPEASY_INVENTORIES_BACKEND"}
    code = ("import sys, speasy as spz\n"
            "from speasy.virtual_products import register_virtual_product\n"
            "register_virtual_product('virtual/a', lambda a, b: None)\n"
            "assert 'speasy_inventory_store' not in sys.modules\n"
            "assert spz.config.inventories.backend.default == 'python'")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         env={**env, "SPEASY_INVENTORIES_BACKEND": "python"})
    assert out.returncode == 0, out.stderr


def test_a_missing_store_falls_back_to_python_with_a_warning():
    out = run("""
        import sys
        sys.modules['speasy_inventory_store'] = None
        import speasy as spz
        from speasy.virtual_products import register_virtual_product
        register_virtual_product('virtual/a', lambda a, b: None)
        assert spz.inventories.tree.virtual.a
        """, SPEASY_INVENTORIES_BACKEND="native")
    assert out.returncode == 0, out.stderr
    assert out.stderr.count("speasy-inventory-store") == 1


def test_an_unknown_backend_is_refused():
    with pytest.raises(ValueError, match="python"):
        spz.config.inventories.backend.type_ctor("sqlite")


def test_a_provider_serves_views_and_a_refresh_replaces_them():
    out = run("""
        from speasy.core.dataprovider import DataProvider
        from speasy.core.inventory import native
        from speasy.core.inventory.indexes import ParameterIndex, make_inventory_node
        import speasy as spz

        class Provider(DataProvider):
            NAME, units, private = "mine", "nT", 0
            def build_inventory(self, root):
                make_inventory_node(root, ParameterIndex, "b", "mine", "b", units=self.units)
                return root
            def build_private_inventory(self, root):
                for i in range(self.private):
                    make_inventory_node(root, ParameterIndex, f"private{i}", "mine", f"private{i}")
                return root

        p = Provider(inventory_disable_proxy=True)
        tree = spz.inventories.tree
        b = tree.mine.b
        assert native.is_view(b) and p.flat_inventory.parameters["b"] is b
        seq = native.INVENTORY.seq
        p.update_inventory()
        assert tree.mine.b is b and native.INVENTORY.seq == seq  # nothing changed: nothing moves
        p.private = 1
        p.update_inventory()
        assert set(p.flat_inventory.parameters) == {"b", "private0"}
        top = native.INVENTORY.find_child(0, "mine")
        assert native.INVENTORY.find_child(top, "private0")  # private products reach the store too
        p.units = "T"
        p.update_inventory()
        assert tree.mine.b.units == "T" and p.flat_inventory.parameters["b"] is tree.mine.b
        assert b.units == "nT"
        """, SPEASY_INVENTORIES_BACKEND="native")
    assert out.returncode == 0, out.stderr


def _completions(root, path, use_jedi):
    completer = pytest.importorskip("IPython.core.completer")
    from IPython.core.interactiveshell import InteractiveShell
    shell = InteractiveShell(user_ns={"root": root})
    shell.Completer.use_jedi = use_jedi
    with completer.provisionalcompleter():
        return {c.text.split(".")[-1] for c in shell.Completer.completions(path, len(path))}


@pytest.mark.parametrize("use_jedi", [True, False])
@pytest.mark.parametrize("path, expected", [("root.", {"MMS", "cat"}), ("root.MMS.ds.", {"b", "start_date"}),
                                            ("root.MMS.ds.b.un", {"units"})])
def test_tab_completion(tree, path, expected, use_jedi, monkeypatch, tmp_path):
    monkeypatch.setenv("IPYTHONDIR", str(tmp_path))  # not in the user's history
    _completions(tree, "root.", use_jedi)
    assert expected <= _completions(tree, path, use_jedi)


def test_tab_completion_never_loads_a_lazy_node(monkeypatch, tmp_path):
    monkeypatch.setenv("IPYTHONDIR", str(tmp_path))
    pytest.importorskip("IPython.core.completer")
    loaded = []

    class LazyIndex(DatasetIndex):
        def __getattr__(self, name):
            if not name.startswith("_"):
                loaded.append(name)
            raise AttributeError(name)

    root = native.editable(SpeasyIndex("root", "p", "root"))
    root.lazy = LazyIndex("lazy", "p", "lazy")
    assert "lazy" in dir(root)
    assert "spz_uid" in dir(root.lazy)
    _completions(root, "root.lazy.child.un", use_jedi=False)
    assert loaded == []
