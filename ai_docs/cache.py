import json
import os
import uuid
from pathlib import Path
from typing import Dict, Optional, Tuple

from .config import ConfigError, parse_int_env
from .utils import ensure_dir


class CacheError(RuntimeError):
    pass


class CacheManager:
    def __init__(self, cache_dir: Path):
        self.cache_dir = cache_dir
        ensure_dir(self.cache_dir)
        self.index_path = self.cache_dir / "index.json"
        self.llm_cache_path = self.cache_dir / "llm_cache.json"
        self._last_llm_cache_snapshot: Optional[Dict[str, str]] = None

    def load_index(self) -> Dict:
        return self._read_json(self.index_path, {"files": {}, "sections": {}})

    def save_index(self, data: Dict) -> None:
        self._write_json_atomic(self.index_path, data)

    def load_llm_cache(self) -> Dict[str, str]:
        exists = self.llm_cache_path.exists()
        data = self._read_json(self.llm_cache_path, {})
        invalid_keys = [
            key
            for key, value in data.items()
            if not isinstance(value, str) or not value.strip()
        ]
        if invalid_keys:
            key = invalid_keys[0]
            raise CacheError(f"Invalid LLM cache file: {self.llm_cache_path}: invalid value for key {key}")
        if exists:
            self._last_llm_cache_snapshot = dict(data)
        else:
            self._last_llm_cache_snapshot = None
        return data

    def has_llm_cache_changed(self, data: Dict[str, str]) -> bool:
        if not self.llm_cache_path.exists():
            return True
        if self._last_llm_cache_snapshot is None:
            return True
        max_entries = self._get_llm_cache_max_entries()
        effective = data if len(data) <= max_entries else self._prune_llm_cache(data)
        return self._last_llm_cache_snapshot != effective

    def save_llm_cache(self, data: Dict[str, str]) -> None:
        invalid_keys = [
            key
            for key, value in data.items()
            if not isinstance(value, str) or not value.strip()
        ]
        if invalid_keys:
            key = invalid_keys[0]
            raise CacheError(f"Invalid LLM cache value for key {key}")
        pruned = self._prune_llm_cache(data)
        self._write_json_atomic(self.llm_cache_path, pruned)
        self._last_llm_cache_snapshot = pruned

    def _get_llm_cache_max_entries(self) -> int:
        max_entries = parse_int_env("AI_DOCS_LLM_CACHE_MAX_ENTRIES", 5000)
        if max_entries < 1:
            raise ConfigError("Invalid environment variable AI_DOCS_LLM_CACHE_MAX_ENTRIES: expected positive integer")
        return max_entries

    def _prune_llm_cache(self, data: Dict[str, str]) -> Dict[str, str]:
        max_entries = self._get_llm_cache_max_entries()
        if len(data) <= max_entries:
            return dict(data)
        return dict(list(data.items())[-max_entries:])

    def _read_json(self, path: Path, default: Dict) -> Dict:
        if not path.exists():
            return default
        try:
            raw = path.read_text(encoding="utf-8")
        except UnicodeDecodeError as exc:
            raise CacheError(f"Invalid UTF-8 cache file: {path}") from exc
        if not raw.strip():
            raise CacheError(f"Invalid JSON cache file: {path}: empty file")
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise CacheError(f"Invalid JSON cache file: {path}") from exc
        if not isinstance(data, dict):
            raise CacheError(f"Invalid JSON cache file: {path}: expected object")
        return data

    def _write_json_atomic(self, path: Path, data: Dict) -> None:
        ensure_dir(path.parent)
        tmp_path = path.with_name(f".{path.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
        try:
            tmp_path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp_path.replace(path)
        except Exception:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
            raise

    def diff_files(self, current_files: Dict[str, Dict]) -> Tuple[Dict, Dict, Dict, Dict]:
        prev = self.load_index().get("files", {})
        added = {}
        modified = {}
        deleted = {}
        unchanged = {}

        for path, meta in current_files.items():
            if path not in prev:
                added[path] = meta
                continue
            if (prev[path].get("hash") != meta.get("hash")
                or prev[path].get("type") != meta.get("type")):
                modified[path] = meta
            else:
                unchanged[path] = meta

        for path, meta in prev.items():
            if path not in current_files:
                deleted[path] = meta

        return added, modified, deleted, unchanged
