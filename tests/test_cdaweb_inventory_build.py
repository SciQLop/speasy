"""CDAWeb inventory builds: one that stops half-way is done again at the next start, and processes building at the
same time never read each other's half-written files."""
import copy
import io
import os
import tarfile
import tempfile
import threading
import time
import unittest
from unittest import mock

from speasy.core.inventory.indexes import SpeasyIndex
from speasy.data_providers.cda import _inventory_builder as builder


class _MemoryIndex:
    def __init__(self):
        self.content = {}

    def get(self, module, key, default=None):
        return copy.deepcopy(self.content.get((module, key), default))

    def set(self, module, key, value):
        self.content[(module, key)] = value

    def pop(self, module, key, default=None):
        return self.content.pop((module, key), default)

    def contains(self, module, key):
        return (module, key) in self.content


def _masters_archive(content: str) -> bytes:
    archive = io.BytesIO()
    with tarfile.open(fileobj=archive, mode="w") as tar:
        for name in ("a.cdf", "b.cdf"):
            info = tarfile.TarInfo(name)
            info.size = len(content)
            tar.addfile(info, io.BytesIO(content.encode()))
    return archive.getvalue()


def _read_all(folder) -> dict:
    contents = {}
    for name in sorted(os.listdir(folder)):
        with open(os.path.join(folder, name)) as f:
            contents[name] = f.read()
    return contents


class _FakeCdaweb(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.version, self.builds, self.masters_read = "v1", [], []
        self.masters_root = f"{folder.name}/masters"
        for target, name, value in (
                (builder, "index", _MemoryIndex()),
                (builder, "_MASTERS_CDF_PATH", self.masters_root),
                (builder.any_files, "any_loc_open", self._download_masters),
                (builder, "load_xml_catalog", self._load_catalog),
                (builder, "update_tree", lambda root, master_cdf_dir: self.masters_read.append(
                    _read_all(master_cdf_dir))),
                (builder.http, "head", lambda url: mock.Mock(headers={"last-modified": self.version})),
                (builder.http, "get", lambda url: mock.Mock(text="<x/>"))):
            patcher = mock.patch.object(target, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _download_masters(self, url):
        return io.BytesIO(_masters_archive(self.version))

    def _load_catalog(self, xml_file_path, root):
        self.builds.append(self.version)
        time.sleep(.05)  # lets a concurrent build start
        root.version = self.version
        return root

    @staticmethod
    def _build():
        return builder.build_inventory(root=SpeasyIndex(provider="cda", name="cda", uid="cda"))


class InterruptedBuild(_FakeCdaweb):
    def test_an_unchanged_inventory_is_not_built_again(self):
        self._build()
        self.assertEqual(self._build().version, "v1")
        self.assertEqual(self.builds, ["v1"])

    def test_an_interrupted_build_is_done_again(self):
        for owner, step in ((builder, "load_xml_catalog"), (builder, "update_tree"),
                            (builder.any_files, "any_loc_open"), (builder.tarfile, "open")):
            for error in (KeyboardInterrupt, OSError):
                with self.subTest(step=step, error=error):
                    self._build()
                    self.version = f"{step} {error}"
                    with mock.patch.object(owner, step, side_effect=error), self.assertRaises(error):
                        self._build()
                    self.assertEqual(self._build().version, self.version)
                    self.assertEqual(self.masters_read[-1], {"a.cdf": self.version, "b.cdf": self.version})

    def test_old_masters_are_deleted(self):
        self._build()
        old, = os.listdir(self.masters_root)
        two_days_ago = time.time() - 2 * 24 * 3600
        os.utime(f"{self.masters_root}/{old}", (two_days_ago, two_days_ago))
        self.version = "v2"
        self._build()
        self.assertEqual(len(os.listdir(self.masters_root)), 1)
        self.assertNotIn(old, os.listdir(self.masters_root))

    def test_an_older_speasy_downloads_the_masters_deleted_here_again(self):
        os.makedirs(self.masters_root)
        with open(f"{self.masters_root}/from_speasy_1_11.cdf", "w"):
            pass
        for key in ("tree_v2", "masters-last-modified", "last_modified_xml"):
            builder.index.set("cdaweb-inventory", key, "v1")
        self._build()
        self.assertNotIn("from_speasy_1_11.cdf", os.listdir(self.masters_root))
        for key in ("tree_v2", "masters-last-modified", "last_modified_xml"):
            self.assertFalse(builder.index.contains("cdaweb-inventory", key))


class ConcurrentBuilds(_FakeCdaweb):
    def _build_in_background(self):
        thread = threading.Thread(target=self._build)
        thread.start()
        return thread

    def test_only_one_process_builds_a_new_version(self):
        threads = [self._build_in_background() for _ in range(4)]
        for thread in threads:
            thread.join(30)
        self.assertEqual(self.builds, ["v1"])

    def test_a_build_that_outlives_its_lock_is_not_disturbed_nor_disturbs(self):
        # Another process took over and built v2 completely while the first one was between its download and its read.
        def overtaken(root, master_cdf_dir):
            if self.version == "v1":
                self.version = "v2"
                self._build()
            root.masters = _read_all(master_cdf_dir)

        with mock.patch.object(builder, "request_locker", mock.MagicMock()), \
                mock.patch.object(builder, "update_tree", overtaken):
            late = self._build()
            self.assertEqual((late.version, set(late.masters.values())), ("v1", {"v1"}))
            saved = self._build()
            self.assertEqual((saved.version, set(saved.masters.values())), ("v2", {"v2"}))


del _FakeCdaweb

if __name__ == "__main__":
    unittest.main()
