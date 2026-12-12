from pathlib import Path
import time
from typing import Dict, List, Optional, Set, Tuple

from .cache import CacheManager
from .generator_shared import is_test_path
from .utils import ensure_dir, sha256_text


def init_cache(cache_dir: Path, use_cache: bool):
    cache = CacheManager(cache_dir)
    llm_cache = cache.load_llm_cache() if use_cache else None
    index_data = cache.load_index()
    prev_files = index_data.get("files", {})
    return cache, llm_cache, index_data, prev_files


def build_file_map(files: List[Dict]) -> Dict[str, Dict]:
    file_map: Dict[str, Dict] = {}
    for f in files:
        meta = {
            "hash": f.get("hash") or sha256_text(f["content"]),
            "size": f["size"],
            "type": f["type"],
            "domains": f["domains"],
            "content": f["content"],
        }
        if f.get("decode_error"):
            meta["decode_error"] = f["decode_error"]
        file_map[f["path"]] = meta
    return file_map


def diff_files(cache: CacheManager, file_map: Dict[str, Dict]):
    return cache.diff_files(file_map)


def ensure_summary_dirs(cache_dir: Path):
    summaries_dir = cache_dir / "intermediate" / "files"
    module_summaries_dir = cache_dir / "intermediate" / "modules"
    config_summaries_dir = cache_dir / "intermediate" / "configs"
    ensure_dir(summaries_dir)
    ensure_dir(module_summaries_dir)
    ensure_dir(config_summaries_dir)
    return summaries_dir, module_summaries_dir, config_summaries_dir


def save_cache_snapshot(
    cache: CacheManager,
    file_map: Dict[str, Dict],
    index_data: Dict,
    llm_cache: Optional[Dict[str, str]],
    use_cache: bool,
    snapshot_files: Optional[Dict[str, Dict]] = None,
    force_llm_cache: bool = False,
) -> None:
    transient_keys = {"content", "summary_text", "module_summary_text", "config_summary_text"}
    files_for_snapshot = snapshot_files if snapshot_files is not None else file_map
    snapshot = {
        "files": {
            path: {k: v for k, v in meta.items() if k not in transient_keys}
            for path, meta in files_for_snapshot.items()
        },
        "sections": index_data.get("sections", {}),
    }
    if "site_generated" in index_data:
        snapshot["site_generated"] = index_data["site_generated"]
    if "language" in index_data:
        snapshot["language"] = index_data["language"]
    if use_cache and llm_cache is not None:
        if force_llm_cache or cache.has_llm_cache_changed(llm_cache):
            cache.save_llm_cache(llm_cache)
    cache.save_index(snapshot)


def build_masked_snapshot(
    file_map: Dict[str, Dict],
    prev_files: Dict[str, Dict],
    changed_paths: Optional[Set[str]],
    deleted_paths: Optional[Set[str]],
) -> Optional[Dict[str, Dict]]:
    if changed_paths is None and deleted_paths is None:
        return None
    changed = set(changed_paths or set())
    deleted = set(deleted_paths or set())
    snapshot = {
        path: dict(meta)
        for path, meta in prev_files.items()
        if path not in deleted
    }
    for path in changed:
        if path in file_map:
            snapshot[path] = file_map[path]
        else:
            snapshot.pop(path, None)
    return snapshot


def carry_unchanged_summaries(
    unchanged: Dict[str, Dict],
    prev_files: Dict[str, Dict],
) -> List[Tuple[str, Dict]]:
    missing_entries: List[Tuple[str, Dict]] = []
    for path, meta in unchanged.items():
        prev = prev_files.get(path, {})
        is_missing = False
        summary_path = prev.get("summary_path")
        if summary_path and Path(summary_path).exists():
            meta["summary_path"] = summary_path
        else:
            is_missing = True
        module_summary_path = prev.get("module_summary_path")
        if meta.get("type") == "code" and not is_test_path(path):
            if module_summary_path and Path(module_summary_path).exists():
                meta["module_summary_path"] = module_summary_path
            else:
                is_missing = True
        config_summary_path = prev.get("config_summary_path")
        if meta.get("type") == "config":
            if config_summary_path and Path(config_summary_path).exists():
                meta["config_summary_path"] = config_summary_path
            else:
                is_missing = True

        if is_missing:
            missing_entries.append((path, meta))

    return missing_entries


def cleanup_orphan_summaries(
    file_map: Dict[str, Dict],
    summaries_dir: Path,
    module_summaries_dir: Path,
    config_summaries_dir: Path,
) -> None:
    referenced_names: Dict[Path, set] = {
        summaries_dir: set(),
        module_summaries_dir: set(),
        config_summaries_dir: set(),
    }
    key_to_dir = {
        "summary_path": summaries_dir,
        "module_summary_path": module_summaries_dir,
        "config_summary_path": config_summaries_dir,
    }
    for meta in file_map.values():
        for key, target_dir in key_to_dir.items():
            raw = meta.get(key)
            if raw:
                referenced_names[target_dir].add(Path(raw).name)

    for summary_dir in (summaries_dir, module_summaries_dir, config_summaries_dir):
        if not summary_dir.exists():
            continue
        referenced = referenced_names[summary_dir]
        to_remove: List[Path] = [
            summary_path
            for summary_path in summary_dir.glob("*.md")
            if summary_path.name not in referenced
        ]
        total = len(to_remove)
        if total:
            done = 0
            start = time.time()
            log_every = 50
            for summary_path in to_remove:
                try:
                    summary_path.unlink()
                except FileNotFoundError:
                    pass
                done += 1
                if done % log_every == 0 or done == total:
                    elapsed = int(time.time() - start)
                    print(f"[ai-docs] cleanup summaries progress: {done}/{total} ({elapsed}s)")


def cleanup_deleted_summaries(deleted: Dict[str, Dict]) -> None:
    total = len(deleted)
    if total:
        done = 0
        start = time.time()
        log_every = 5
    for path, meta in deleted.items():
        summary_path = meta.get("summary_path")
        if summary_path:
            try:
                Path(summary_path).unlink()
            except FileNotFoundError:
                pass
        module_summary_path = meta.get("module_summary_path")
        if module_summary_path:
            try:
                Path(module_summary_path).unlink()
            except FileNotFoundError:
                pass
        config_summary_path = meta.get("config_summary_path")
        if config_summary_path:
            try:
                Path(config_summary_path).unlink()
            except FileNotFoundError:
                pass
        if total:
            done += 1
            if done % log_every == 0 or done == total:
                elapsed = int(time.time() - start)
                print(f"[ai-docs] cleanup deleted summaries progress: {done}/{total} ({elapsed}s)")
