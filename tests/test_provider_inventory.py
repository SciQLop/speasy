"""How ProviderInventory lists the products of a tree."""
import pytest

from speasy.core.hapi.inventory import HapiDatasetIndex
from speasy.core.inventory import ProviderInventory
from speasy.core.inventory.indexes import DatasetIndex, ParameterIndex, SpeasyIndex, make_inventory_node


def build_tree():
    root = SpeasyIndex("p", "p", "p")
    ds = make_inventory_node(root, DatasetIndex, "ds", "p", "ds")
    make_inventory_node(ds, ParameterIndex, "b", "p", "ds/b")
    make_inventory_node(root, HapiDatasetIndex, "hapi", "p", "hapi", hapi_loaded=True)
    return root


def listed(root):
    flat = ProviderInventory()
    flat.update(root)
    return flat


def test_very_deep_trees_are_listed():
    root = node = SpeasyIndex("p", "p", "p")
    for _ in range(20000):
        node.__dict__["child"] = node = SpeasyIndex("n", "p", "n")
    node.__dict__["b"] = ParameterIndex("b", "p", "b")
    assert list(listed(root).parameters) == ["b"]
    while root is not None:  # freeing it at once would recurse as deep
        root = root.__dict__.pop("child", None)


def test_a_cycle_ends():
    root = build_tree()
    root.ds.b.__dict__["back"] = root
    assert list(listed(root).parameters) == ["ds/b"]


def test_products_are_listed_in_tree_order_and_the_last_of_a_uid_wins():
    root = SpeasyIndex("p", "p", "p")
    for folder in "xy":
        parent = make_inventory_node(root, SpeasyIndex, folder, "p", folder)
        for uid in (f"{folder}1", "shared", f"{folder}2"):
            make_inventory_node(parent, ParameterIndex, uid, "p", uid)
    parameters = listed(root).parameters
    assert list(parameters) == ["x1", "shared", "x2", "y1", "y2"]
    assert parameters["shared"] is root.y.shared


def sciqlop_register_nodes(self, node):
    """What SciQLop 0.14 replaces ProviderInventory._register_nodes with (plugins/speasy_provider)."""
    stack = [node]
    visited = set()
    while stack:
        current = stack.pop()
        if not isinstance(current, SpeasyIndex) or id(current) in visited:
            continue
        visited.add(id(current))
        for child in current.__dict__.values():
            self._type_lookup.get(type(child), lambda _: None)(child)
            stack.append(child)


@pytest.mark.parametrize("backend", ["python", "native"])
def test_released_sciqlop_versions_can_still_list_products(monkeypatch, backend):
    monkeypatch.setattr(ProviderInventory, "_register_nodes", sciqlop_register_nodes)
    root = build_tree()
    if backend == "native":
        pytest.importorskip("speasy_inventory_store")
        from speasy.core.inventory import native
        root = native.mount(root, "test_provider")
        root.ds.mine = 1  # a tree written to is listed by visiting its nodes
    flat = listed(root)
    assert set(flat.parameters) == {"ds/b"}
    assert set(flat.datasets) == {"ds", "hapi"}
    assert flat.datasets["ds"] is root.ds
