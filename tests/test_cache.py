import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ai_docs.cache import CacheError, CacheManager
from ai_docs.generator_cache import build_masked_snapshot, init_cache, save_cache_snapshot


class CacheManagerTests(unittest.TestCase):
    def test_diff_files(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = CacheManager(Path(tmp))
            current = {
                "a.txt": {"hash": "1"},
                "b.txt": {"hash": "2"},
            }
            added, modified, deleted, unchanged = cache.diff_files(current)
            self.assertIn("a.txt", added)
            self.assertIn("b.txt", added)
            self.assertEqual(modified, {})
            self.assertEqual(deleted, {})

            cache.save_index({"files": current, "sections": {}})
            current2 = {
                "a.txt": {"hash": "1"},
                "b.txt": {"hash": "3"},
                "c.txt": {"hash": "4"},
            }
            added, modified, deleted, unchanged = cache.diff_files(current2)
            self.assertIn("c.txt", added)
            self.assertIn("b.txt", modified)
            self.assertIn("a.txt", unchanged)
            self.assertEqual(deleted, {})

            cache.save_index({"files": current2, "sections": {}})
            current3 = {
                "a.txt": {"hash": "1"},
            }
            added, modified, deleted, unchanged = cache.diff_files(current3)
            self.assertIn("b.txt", deleted)
            self.assertIn("c.txt", deleted)

    def test_build_masked_snapshot_preserves_unmasked_previous_files(self):
        prev = {
            "a.py": {"hash": "old-a", "summary_path": "a.md"},
            "b.py": {"hash": "old-b", "summary_path": "b.md"},
            "deleted.py": {"hash": "old-d", "summary_path": "d.md"},
        }
        current = {
            "a.py": {"hash": "new-a", "summary_path": "new-a.md"},
            "b.py": {"hash": "new-b"},
        }

        snapshot = build_masked_snapshot(
            current,
            prev,
            changed_paths={"a.py"},
            deleted_paths={"deleted.py"},
        )

        self.assertEqual(snapshot["a.py"]["hash"], "new-a")
        self.assertEqual(snapshot["b.py"]["hash"], "old-b")
        self.assertNotIn("deleted.py", snapshot)

    def test_corrupt_index_raises_cache_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = CacheManager(Path(tmp))
            cache.index_path.write_text("{broken", encoding="utf-8")

            with self.assertRaises(CacheError):
                cache.load_index()

    def test_corrupt_llm_cache_raises_cache_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = CacheManager(Path(tmp))
            cache.llm_cache_path.write_text("{broken", encoding="utf-8")

            with self.assertRaises(CacheError):
                cache.load_llm_cache()

    def test_invalid_llm_cache_values_raise_cache_error(self):
        cases = [
            {"key": None},
            {"key": ""},
            {"key": "   "},
        ]
        for payload in cases:
            with self.subTest(payload=payload):
                with tempfile.TemporaryDirectory() as tmp:
                    cache = CacheManager(Path(tmp))
                    cache.llm_cache_path.write_text(json.dumps(payload), encoding="utf-8")

                    with self.assertRaises(CacheError):
                        cache.load_llm_cache()

    def test_invalid_utf8_cache_raises_cache_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = CacheManager(Path(tmp))
            cache.index_path.write_bytes(b'{"files": {}, "sections": {}}\xff')

            with self.assertRaises(CacheError):
                cache.load_index()

    def test_empty_existing_cache_raises_cache_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = CacheManager(Path(tmp))
            cache.index_path.write_text("", encoding="utf-8")

            with self.assertRaises(CacheError):
                cache.load_index()

    def test_save_index_uses_atomic_temp_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = CacheManager(Path(tmp))

            cache.save_index({"files": {"a.py": {"hash": "1"}}, "sections": {}})

            self.assertTrue(cache.index_path.exists())
            self.assertFalse((Path(tmp) / ".index.json.tmp").exists())
            self.assertEqual(cache.load_index()["files"]["a.py"]["hash"], "1")

    def test_save_llm_cache_prunes_to_configured_max_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = CacheManager(Path(tmp))
            env = {**os.environ, "AI_DOCS_LLM_CACHE_MAX_ENTRIES": "2"}

            with patch.dict(os.environ, env, clear=True):
                cache.save_llm_cache({"a": "one", "b": "two", "c": "three"})

            self.assertEqual(cache.load_llm_cache(), {"b": "two", "c": "three"})

    def test_atomic_write_leaves_no_tmp_files_on_success_or_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp_dir = Path(tmp)
            cache = CacheManager(tmp_dir)

            cache.save_index({"files": {"a.py": {"hash": "1"}}, "sections": {}})
            self.assertEqual(list(tmp_dir.glob("*.tmp")), [])

            with patch.object(Path, "replace", side_effect=OSError("disk full")):
                with self.assertRaises(OSError):
                    cache.save_index({"files": {"a.py": {"hash": "2"}}, "sections": {}})

            self.assertEqual(list(tmp_dir.glob("*.tmp")), [])
            self.assertEqual(cache.load_index()["files"]["a.py"]["hash"], "1")

    def test_save_cache_snapshot_skips_unchanged_llm_cache(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            cache, llm_cache, index_data, _ = init_cache(cache_dir, use_cache=True)
            file_map = {"a.py": {"hash": "1"}}

            with patch.object(cache, "save_llm_cache", wraps=cache.save_llm_cache) as save_llm:
                # First snapshot creates llm_cache.json because it does not exist yet
                save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                self.assertEqual(save_llm.call_count, 1)
                self.assertTrue(cache.llm_cache_path.exists())

                # Repeated snapshot without llm_cache changes skips rewriting llm_cache.json
                save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                self.assertEqual(save_llm.call_count, 1)

                # Adding a new key triggers saving
                llm_cache["k1"] = "v1"
                save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                self.assertEqual(save_llm.call_count, 2)

                # Updating an existing key triggers saving
                llm_cache["k1"] = "v2"
                save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                self.assertEqual(save_llm.call_count, 3)

                # Another unchanged snapshot skips saving
                save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                self.assertEqual(save_llm.call_count, 3)

            # Re-initializing from existing llm_cache.json also skips rewrite when unchanged
            cache2, llm_cache2, index_data2, _ = init_cache(cache_dir, use_cache=True)
            with patch.object(cache2, "save_llm_cache", wraps=cache2.save_llm_cache) as save_llm2:
                save_cache_snapshot(cache2, file_map, index_data2, llm_cache2, use_cache=True)
                self.assertEqual(save_llm2.call_count, 0)
                self.assertEqual(cache2.load_llm_cache(), {"k1": "v2"})

    def test_save_cache_snapshot_force_llm_cache_rewrites_unchanged(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            cache, llm_cache, index_data, _ = init_cache(cache_dir, use_cache=True)
            file_map = {"a.py": {"hash": "1"}}
            llm_cache["k1"] = "v1"

            with patch.object(cache, "save_llm_cache", wraps=cache.save_llm_cache) as save_llm:
                save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                self.assertEqual(save_llm.call_count, 1)

                save_cache_snapshot(
                    cache,
                    file_map,
                    index_data,
                    llm_cache,
                    use_cache=True,
                    force_llm_cache=True,
                )
                self.assertEqual(save_llm.call_count, 2)

    def test_save_cache_snapshot_pruning_skips_unchanged_and_saves_new_entries(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache_dir = Path(tmp)
            env = {**os.environ, "AI_DOCS_LLM_CACHE_MAX_ENTRIES": "2"}
            with patch.dict(os.environ, env, clear=True):
                cache, llm_cache, index_data, _ = init_cache(cache_dir, use_cache=True)
                file_map = {"a.py": {"hash": "1"}}
                llm_cache.update({"a": "one", "b": "two", "c": "three"})

                with patch.object(cache, "save_llm_cache", wraps=cache.save_llm_cache) as save_llm:
                    save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                    self.assertEqual(save_llm.call_count, 1)
                    self.assertEqual(cache.load_llm_cache(), {"b": "two", "c": "three"})

                    # Same unpruned dict -> pruned state is unchanged -> skip rewrite
                    save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                    self.assertEqual(save_llm.call_count, 1)

                    # Adding a new entry changes pruned state -> triggers rewrite
                    llm_cache["d"] = "four"
                    save_cache_snapshot(cache, file_map, index_data, llm_cache, use_cache=True)
                    self.assertEqual(save_llm.call_count, 2)
                    self.assertEqual(cache.load_llm_cache(), {"c": "three", "d": "four"})


if __name__ == "__main__":
    unittest.main()


def test_type_change_is_modified(tmp_path):
    cache = CacheManager(tmp_path)
    cache.save_index({"files": {"file.txt": {"hash": "same", "type": "doc"}}})
    _, modified, _, unchanged = cache.diff_files({"file.txt": {"hash": "same", "type": "code"}})
    assert "file.txt" in modified
    assert not unchanged
