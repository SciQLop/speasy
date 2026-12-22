#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Tests for the diskcache -> sciqlop-cache migration."""
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import diskcache
import pysciqlop_cache as sc

from speasy.core.cache.cache import (
    Cache,
    _migrate_legacy_diskcache,
    _is_legacy_diskcache_layout,
    _warn_if_backup_present,
    migration_backups,
    delete_migration_backups,
)
from speasy.core.index.speasy_index import SpeasyIndex


class LegacyDiskcacheMigration(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="spz_mig_")
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        # _migrate_legacy_diskcache leaves a <path>.diskcache.backup sibling
        self.addCleanup(shutil.rmtree, f"{self.root}.diskcache.backup", ignore_errors=True)
        self.addCleanup(shutil.rmtree, f"{self.root}.sciqlop_migrating", ignore_errors=True)

    def test_large_value_survives_migration(self):
        """Large values are stored by sciqlop-cache as external files referenced
        by absolute path. ``_migrate_legacy_diskcache`` migrates into a staging
        directory then renames it to the final path -- which orphans every
        external (large) value while inline (small) values survive. This is the
        desync that drops ``proxy_inventories/<provider>`` to ``None`` while the
        ``proxy_inventories_save_date`` datetime stays, crashing provider init.
        """
        legacy = diskcache.Cache(self.root)
        big = {"payload": "x" * 200_000}      # large -> externalized to a file
        legacy["proxy_inventories/amda"] = big
        legacy["proxy_inventories_save_date/amda"] = "2024-01-01T00:00:00+00:00"
        legacy.close()

        self.assertTrue(_migrate_legacy_diskcache(self.root))

        migrated = sc.Index(path=self.root)
        self.assertEqual(
            migrated.get("proxy_inventories/amda", None), big,
            "large value was orphaned by the migration's directory rename")
        self.assertEqual(
            migrated.get("proxy_inventories_save_date/amda", None),
            "2024-01-01T00:00:00+00:00")

    def test_move_true_empties_the_legacy_backup_as_entries_migrate(self):
        """move=True (the migrate_by_moving config option) deletes each legacy
        entry as soon as it's migrated, instead of preserving the whole legacy
        cache as a rollback backup -- trades the safety net for much less peak
        disk usage during migration."""
        legacy = diskcache.Cache(self.root)
        legacy["some_key"] = "some_value"
        legacy.close()

        self.assertTrue(_migrate_legacy_diskcache(self.root, move=True))

        backup = f"{self.root}.diskcache.backup"
        remaining = diskcache.Cache(backup)
        self.assertEqual(list(remaining), [],
                         "legacy entries should be deleted once migrated in move mode")

        migrated = sc.Index(path=self.root)
        self.assertEqual(migrated.get("some_key", None), "some_value")

    def test_cache_construction_honors_migrate_by_moving_config(self):
        """migrate_by_moving (env var SPEASY_CACHE_MIGRATE_BY_MOVING) is what a real
        user actually sets -- confirm Cache() picks it up end-to-end, not just
        _migrate_legacy_diskcache's own move= parameter in isolation. Cache()
        migrates at "<cache_path>/<cache_type>" (default cache_type "Cache"), so
        the legacy layout must live there, not at self.root directly."""
        full_path = f"{self.root}/Cache"
        self.addCleanup(shutil.rmtree, f"{full_path}.diskcache.backup", ignore_errors=True)
        legacy = diskcache.Cache(full_path)
        legacy["some_key"] = "some_value"
        legacy.close()

        with mock.patch.dict(os.environ, {"SPEASY_CACHE_MIGRATE_BY_MOVING": "true"}):
            Cache(self.root)

        backup = f"{full_path}.diskcache.backup"
        remaining = diskcache.Cache(backup)
        self.assertEqual(list(remaining), [],
                         "legacy entries should be deleted once migrated in move mode")

    def test_corrupted_cache_db_is_deleted_and_speasy_still_starts(self):
        """A corrupted sciqlop-cache.db (e.g. left behind by a move-mode migration
        interrupted mid-way, or unrelated disk corruption) makes the native backend
        raise on open. Since Cache() is constructed at Speasy import time
        (speasy/core/cache/_instance.py), letting that exception propagate would
        crash every ``import speasy`` until the user manually deleted the offending
        directory. Speasy must instead delete the broken directory (it has no
        rollback value -- it's corrupted) and start fresh."""
        full_path = f"{self.root}/Cache"
        os.makedirs(full_path, exist_ok=True)
        with open(os.path.join(full_path, "sciqlop-cache.db"), "wb") as f:
            f.write(b"not a real sqlite database")

        cache = Cache(self.root)  # must not raise
        cache.set("k", "v")
        self.assertEqual(cache.get("k"), "v")

        leftovers = [p for p in os.listdir(self.root) if p != "Cache"]
        self.assertEqual(leftovers, [], "the corrupted directory should be deleted, not left around")

    def test_corrupted_index_db_is_deleted_and_speasy_still_starts(self):
        """Same corruption-recovery guarantee for the inventory disk-index
        (SpeasyIndex), which is also constructed at Speasy import time
        (speasy/core/index/__init__.py)."""
        os.makedirs(self.root, exist_ok=True)
        with open(os.path.join(self.root, "sciqlop-cache.db"), "wb") as f:
            f.write(b"not a real sqlite database")

        with mock.patch.dict(os.environ, {"SPEASY_INDEX_PATH": self.root}):
            index = SpeasyIndex()  # must not raise
            index.set("mod", "key", "value")
            self.assertEqual(index.get("mod", "key"), "value")

        leftovers = [p for p in os.listdir(os.path.dirname(self.root))
                     if p.startswith(f"{os.path.basename(self.root)}.")]
        self.assertEqual(leftovers, [], "no corrupted-directory leftovers should remain")

    def test_index_pop_of_missing_key_returns_default(self):
        """pysciqlop-cache 0.2 made ``Index.pop(missing)`` raise KeyError; SpeasyIndex.pop
        must keep returning a default instead."""
        with mock.patch.dict(os.environ, {"SPEASY_INDEX_PATH": self.root}):
            index = SpeasyIndex()
            self.assertIsNone(index.pop("mod", "missing"))
            self.assertEqual(index.pop("mod", "missing", "d"), "d")
            index.set("mod", "key", "value")
            self.assertEqual(index.pop("mod", "key"), "value")

    def test_falls_back_gracefully_when_diskcache_unavailable(self):
        """diskcache is a required runtime dependency, but ``migrate()`` imports it lazily
        inside its own body, so an unusual install (e.g. ``--no-deps``) missing it must not
        crash the caller when a legacy cache is detected -- it should log and leave the
        legacy cache untouched so Speasy falls back to a fresh cache at the same path.
        """
        legacy = diskcache.Cache(self.root)
        legacy["some_key"] = "some_value"
        legacy.close()

        with mock.patch.dict(sys.modules, {"diskcache": None}):
            migrated = _migrate_legacy_diskcache(self.root)

        self.assertFalse(migrated)
        self.assertTrue(
            os.path.isfile(os.path.join(self.root, "cache.db")),
            "legacy cache should be left untouched when migration can't run")

    def test_falls_back_gracefully_when_migration_hits_an_incompatible_entry(self):
        """A single legacy entry that fails to deserialize (e.g. pickled by an
        incompatible numpy version -- a real, previously-seen symptom is
        AttributeError: Can't get attribute '_reconstruct' on a numpy internal
        module that moved between major versions) must not abort the whole
        migration and crash the caller: pysciqlop_cache.migrate.migrate() iterates
        every legacy entry with no per-entry error containment, so one bad entry
        currently propagates straight out. Note this is distinct from a
        ModuleNotFoundError (an ImportError subclass), which the branch above
        already handles gracefully by coincidence -- AttributeError is not, and
        hits the (currently re-raising) generic except Exception branch instead.
        This must degrade the same way a missing dependency already does:
        restore the legacy cache, log, and let Speasy fall back to it."""
        legacy = diskcache.Cache(self.root)
        legacy["some_key"] = "some_value"
        legacy.close()

        with mock.patch("pysciqlop_cache.migrate.migrate",
                        side_effect=AttributeError(
                            "Can't get attribute '_reconstruct' on <module 'numpy.core.multiarray'>")):
            migrated = _migrate_legacy_diskcache(self.root)

        self.assertFalse(migrated)
        self.assertTrue(
            os.path.isfile(os.path.join(self.root, "cache.db")),
            "legacy cache should be left untouched when migration fails")

    def test_switching_back_to_pre_18_and_forward_again_merges_the_new_entries(self):
        """A user who switches back to a pre-1.8 Speasy version (which knows nothing
        about sciqlop-cache) after already migrating, then fetches new data, ends up
        with a fresh legacy cache.db sitting next to the live sciqlop-cache.db --
        _is_legacy_diskcache_layout treats that as already-migrated and skips it
        entirely, silently losing everything cached during that pre-1.8 session on
        the next switch back to 1.8+."""
        # Run 1: pre-1.8, first use.
        legacy = diskcache.Cache(self.root)
        legacy["old_key"] = "value_from_pre18_run1"
        legacy.close()

        # Run 2: switch to 1.8+, triggers the real migration.
        self.assertTrue(_migrate_legacy_diskcache(self.root))
        live = sc.Cache(cache_path=self.root, max_size=int(20e9))
        self.assertEqual(live.get("old_key", None), "value_from_pre18_run1")

        # Run 3: switch back to pre-1.8, which writes its own fresh diskcache
        # (it has no idea sciqlop-cache exists) alongside the live one.
        legacy2 = diskcache.Cache(self.root)
        legacy2["new_key_from_run3"] = "value_from_pre18_run3"
        legacy2.close()

        # Run 4: switch to 1.8+ again -- must recover the new entry, not lose it.
        _migrate_legacy_diskcache(self.root)
        live2 = sc.Cache(cache_path=self.root, max_size=int(20e9))
        self.assertEqual(live2.get("new_key_from_run3", None), "value_from_pre18_run3")
        self.assertEqual(live2.get("old_key", None), "value_from_pre18_run1")

    def _write_with_a_pre_18_speasy(self, path):
        legacy = diskcache.Cache(path)
        legacy["module/from_old_version"] = {"payload": "x" * 200_000}
        legacy.close()

    def test_entries_of_an_older_version_are_merged_into_the_index(self):
        with mock.patch("speasy.core.index.speasy_index.index_cfg.path", return_value=self.root):
            live = SpeasyIndex()
            live.set("module", "key", "live")
            live._index.close()
            self._write_with_a_pre_18_speasy(self.root)
            merged = SpeasyIndex()
            self.assertEqual(merged.get("module", "key"), "live")
            self.assertEqual(merged.get("module", "from_old_version"), {"payload": "x" * 200_000})

    def test_entries_of_an_older_version_are_merged_into_the_cache(self):
        live = Cache(self.root)
        live["key"] = "live"
        live._data.close()
        self._write_with_a_pre_18_speasy(f"{self.root}/Cache")
        merged = Cache(self.root)
        self.assertEqual(merged["key"], "live")
        self.assertEqual(merged["module/from_old_version"], {"payload": "x" * 200_000})

    def test_stray_legacy_file_does_not_trigger_false_positive(self):
        """Real-world caches that migrated with an older pysciqlop-cache release can
        end up with a stray ``cache.db`` (diskcache's own filename) sitting next to
        the current backend's ``sciqlop-cache.db``, left over from before the file
        was renamed upstream. ``_is_legacy_diskcache_layout`` must not treat that
        leftover as a legacy layout needing (re-)migration -- presence of
        ``sciqlop-cache.db`` proves this directory is already on the new backend.
        Getting this wrong is dangerous: if a user later deletes the
        ``.diskcache.backup`` (as documented, once they've verified the cache
        works), the next import would see no backup and attempt to re-migrate a
        cache that never needed it, renaming the live cache away and feeding it to
        ``diskcache.Cache()``.
        """
        cache = sc.Cache(cache_path=self.root, max_size=int(20e9))
        cache.set("some_key", "some_value")
        del cache

        # Simulate the leftover from an older pysciqlop-cache release.
        with open(os.path.join(self.root, "cache.db"), "wb") as f:
            f.write(b"not a real diskcache database")

        self.assertFalse(_is_legacy_diskcache_layout(Path(self.root)))
        self.assertFalse(_migrate_legacy_diskcache(self.root))
        self.assertTrue(
            os.path.isfile(os.path.join(self.root, "sciqlop-cache.db")),
            "the live cache must be left untouched")

    def test_migration_backups_lists_and_deletes(self):
        """migration_backups()/delete_migration_backups() must find and remove
        the backup(s) _migrate_legacy_diskcache creates, without touching the
        live migrated cache.
        """
        legacy = diskcache.Cache(self.root)
        legacy["some_key"] = "some_value"
        legacy.close()
        self.assertTrue(_migrate_legacy_diskcache(self.root))

        backup = f"{self.root}.diskcache.backup"
        with mock.patch("speasy.core.cache.cache._known_migratable_paths", return_value=[self.root]):
            self.assertEqual(migration_backups(), [backup])
            deleted = delete_migration_backups()

        self.assertEqual(deleted, [backup])
        self.assertFalse(os.path.exists(backup))
        self.assertTrue(
            os.path.isfile(os.path.join(self.root, "sciqlop-cache.db")),
            "the live cache must be left untouched")

    def test_migration_backups_empty_when_none_exist(self):
        with mock.patch("speasy.core.cache.cache._known_migratable_paths", return_value=[self.root]):
            self.assertEqual(migration_backups(), [])
            self.assertEqual(delete_migration_backups(), [])

    def test_warn_if_backup_present_reminds_until_deleted(self):
        """The reminder must fire every time a backup is still around, and stop
        once it's gone -- this is what nags the user on each import."""
        legacy = diskcache.Cache(self.root)
        legacy["some_key"] = "some_value"
        legacy.close()
        self.assertTrue(_migrate_legacy_diskcache(self.root))

        with self.assertLogs("speasy.core.cache.cache", level="WARNING") as ctx:
            _warn_if_backup_present(self.root)
        self.assertIn("delete_migration_backups", ctx.output[0])

        shutil.rmtree(f"{self.root}.diskcache.backup")
        with self.assertNoLogs("speasy.core.cache.cache", level="WARNING"):
            _warn_if_backup_present(self.root)


if __name__ == "__main__":
    unittest.main()
